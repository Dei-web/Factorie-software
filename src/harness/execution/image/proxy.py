"""Proxy de salida de los proyectos: solo HTTPS (CONNECT al puerto 443) hacia los dominios permitidos.

Corre en su propio contenedor, escucha en un socket Unix y no depende del paquete ``harness``.
Uso: ``proxy.py <socket> <dominio>...`` (``*.ejemplo.com`` permite sus subdominios).
"""

import asyncio
import contextlib
import ipaddress
import os
import socket
import sys

IDLE_TIMEOUT = 600


def is_allowed(host: str, domains: list[str]) -> bool:
    return any(host.endswith(d[1:]) if d.startswith("*.") else host == d for d in domains)


def is_public(address: str) -> bool:
    """Descarta loopback, redes privadas, metadatos cloud, CGNAT y multicast."""
    ip = ipaddress.ip_address(address)
    return ip.is_global and not ip.is_multicast


async def resolve(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, family=socket.AF_INET, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await asyncio.wait_for(reader.read(65536), IDLE_TIMEOUT):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


class Proxy:
    def __init__(self, domains: list[str]):
        self.domains = domains

    async def _open(self, target: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        host, _, port = target.rpartition(":")
        host = host.lower().rstrip(".")
        if port != "443" or not is_allowed(host, self.domains):
            raise PermissionError(f"destino no permitido: {target}")
        # Se conecta a la IP comprobada, no al nombre: otra resolución podría dar otra dirección.
        address = next((ip for ip in await resolve(host) if is_public(ip)), None)
        if address is None:
            raise PermissionError(f"{host} no resuelve a una direccion publica")
        return await asyncio.wait_for(asyncio.open_connection(address, 443), 15)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream = None
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
            method, target, *_ = head.split(b"\r\n", 1)[0].decode("latin-1").split() + ["", ""]
            try:
                if method != "CONNECT":
                    raise PermissionError(f"solo se permite HTTPS: {method} {target[:200]}")
                upstream_reader, upstream = await self._open(target)
            except PermissionError as error:
                print(f"DENEGADO {error}"[:300].encode("ascii", "replace").decode(), flush=True)
                body = f"Proxy de Factorie: {error}\n".encode("utf-8", "replace")
                writer.write(
                    b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Type: text/plain; charset=utf-8\r\n"
                    b"Content-Length: %d\r\n\r\n%s" % (len(body), body)
                )
                await writer.drain()
                return
            except OSError:  # DNS, conexión rechazada o timeout
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                return
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            async with asyncio.TaskGroup() as group:
                group.create_task(_pipe(reader, upstream))
                group.create_task(_pipe(upstream_reader, writer))
        except* (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass  # el cliente o el servidor cortaron la conexión
        finally:
            for stream in (writer, upstream):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()


async def main(path: str, domains: list[str]) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    server = await asyncio.start_unix_server(Proxy(domains).handle, path)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2:]))
