"""Abre en tu navegador un servidor que corre dentro del contenedor de un proyecto.

    uv run harness-preview <proyecto> 'uv run uvicorn main:app --port 8000'
    uv run harness-preview <proyecto> --port 5173 'npm run dev'

Sin comando, solo conecta con un servidor que ya esté en marcha. El contenedor no publica puertos
(en red controlada ni siquiera tiene red): cada conexión pasa por un ``docker exec``.
"""

import argparse
import asyncio
import contextlib
import json
import re
import sys
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from harness.config.agent_config import load_config
from harness.config.settings import GENERATED_PROJECTS_DIR
from harness.execution.policy import RuntimePolicy
from harness.execution.runtime import DockerRuntime, ServerProcess, open_container

_MAX_LOG = 5 * 1024 * 1024


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(ConnectionError):
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()


async def start_bridge(runtime: DockerRuntime, port: int, listen: int = 0) -> asyncio.Server:
    """Servidor en 127.0.0.1 que reenvía a ``localhost:port`` del contenedor."""
    command = runtime.service_command(["socat", "-", f"TCP:localhost:{port}"], {})

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        assert process.stdin is not None and process.stdout is not None
        upload = asyncio.create_task(_copy(reader, process.stdin))
        try:
            await _copy(process.stdout, writer)
        finally:
            upload.cancel()
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
            writer.close()

    return await asyncio.start_server(handle, "127.0.0.1", listen)


# ------------------------------------------------------------------------- panel web
@dataclass
class Preview:
    runtime: DockerRuntime
    command: str
    port: int
    process: ServerProcess
    bridge: asyncio.Server
    log: IO[bytes]
    started_at: float = field(default_factory=time.time)
    ready: bool = False
    monitor: asyncio.Task[None] | None = None

    def describe(self) -> dict[str, Any]:
        exit_code = self.process.poll()
        size = self.log.seek(0, 2)
        self.log.seek(max(0, size - 20_000))
        text = self.log.read().decode("utf-8", "replace")
        return {
            "command": self.command,
            "port": self.port,
            "state": "exited" if exit_code is not None else "ready" if self.ready else "starting",
            "exit_code": exit_code,
            "url": f"http://localhost:{self.bridge.sockets[0].getsockname()[1]}" if self.bridge.sockets else None,
            "started_at": self.started_at,
            "log": re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text),
        }


class PreviewManager:
    """Un servidor por proyecto, lanzado desde el panel. Todo se llama desde el bucle del servidor web."""

    def __init__(self) -> None:
        self._items: dict[Path, Preview] = {}
        self._locks: defaultdict[Path, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def start(self, workdir: Path, policy: RuntimePolicy, command: str, port: int) -> None:
        async with self._locks[workdir]:
            await self._stop(workdir)
            runtime = await asyncio.to_thread(open_container, workdir, policy)
            # Modo «a»: permite recortar el archivo mientras el servidor sigue escribiendo al final.
            log = tempfile.TemporaryFile("a+b")
            process = await asyncio.to_thread(runtime.start_server, command, log)
            bridge = await start_bridge(runtime, port)
            preview = Preview(runtime, command, port, process, bridge, log)
            preview.monitor = asyncio.create_task(self._watch(preview))
            self._items[workdir] = preview

    @staticmethod
    async def _watch(preview: Preview) -> None:
        while preview.process.poll() is None:
            if not preview.ready:
                status, _ = await asyncio.to_thread(preview.runtime.fetch, f"http://localhost:{preview.port}/", 2)
                preview.ready = status is not None
            if preview.log.seek(0, 2) > _MAX_LOG:
                preview.log.truncate(0)
            await asyncio.sleep(1)
        preview.bridge.close()

    async def _stop(self, workdir: Path) -> None:
        preview = self._items.pop(workdir, None)
        if preview is None:
            return
        if preview.monitor is not None:
            preview.monitor.cancel()
        preview.bridge.close()
        await asyncio.to_thread(preview.process.stop)
        await asyncio.to_thread(preview.runtime.kill_all)
        preview.log.close()

    async def stop(self, workdir: Path) -> None:
        async with self._locks[workdir]:
            await self._stop(workdir)

    async def stop_all(self) -> None:
        for workdir in list(self._items):
            await self.stop(workdir)

    def describe(self, workdir: Path) -> dict[str, Any] | None:
        preview = self._items.get(workdir)
        return preview.describe() if preview else None


def suggest_command(workdir: Path) -> dict[str, Any] | None:
    """Comando probable para arrancar el proyecto; el usuario puede cambiarlo."""

    def read(name: str) -> str:
        path = workdir / name
        # El proyecto no es de confianza: no se siguen enlaces hacia fuera de su carpeta.
        if not path.is_file() or not path.resolve().is_relative_to(workdir.resolve()):
            return ""
        with path.open("rb") as file:
            return file.read(200_000).decode("utf-8", "replace")

    try:
        package = json.loads(read("package.json") or "{}")
        scripts = package.get("scripts") or {}
        script = next((name for name in ("dev", "start") if name in scripts), None)
        if script:
            return {"command": f"npm install && npm run {script}", "port": 5173 if "vite" in str(scripts[script]) else 3000}
    except (ValueError, AttributeError, TypeError):
        pass
    run = "uv run"
    if not (workdir / "pyproject.toml").is_file() and (workdir / "requirements.txt").is_file():
        run = "uv run --with-requirements requirements.txt"
    for name in ("main.py", "app.py", "app/main.py", "src/main.py"):
        source = read(name)
        module = name.removesuffix(".py").replace("/", ".")
        if match := re.search(r"^(\w+)\s*(?::.*)?=\s*FastAPI\(", source, re.M):
            return {"command": f"{run} uvicorn {module}:{match[1]} --port 8000", "port": 8000}
        if re.search(r"=\s*Flask\(", source):
            return {"command": f"{run} flask --app {module} run --port 8000", "port": 8000}
    if (workdir / "index.html").is_file():
        return {"command": "python3 -m http.server 8000", "port": 8000}
    return None


# ------------------------------------------------------------------------------- CLI
async def _serve(runtime: DockerRuntime, port: int, listen: int, command: str | None) -> None:
    process = runtime.start_server(command, sys.stdout.buffer) if command else None
    try:
        server = await start_bridge(runtime, port, listen)
        print(f"{runtime.workdir.name} · http://localhost:{server.sockets[0].getsockname()[1]}  (Ctrl+C para salir)")
        sys.stdout.flush()
        while process is None or process.poll() is None:
            await asyncio.sleep(0.5)
        print(f"El servidor terminó (código {process.returncode}).")
    finally:
        if process is not None:
            process.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description="Ver en el navegador la app de un proyecto")
    parser.add_argument("project", help="carpeta dentro de generated_projects/")
    parser.add_argument("command", nargs="?", help="comando que arranca el servidor, entre comillas")
    parser.add_argument("--port", type=int, default=8000, help="puerto dentro del contenedor (8000)")
    parser.add_argument("--listen", type=int, default=0, help="puerto en tu máquina (uno libre)")
    args = parser.parse_args()

    policy = load_config().sandbox
    if policy.mode != "docker":
        sys.exit("El modo local no usa contenedores: abre el puerto del servidor directamente.")
    workdir = GENERATED_PROJECTS_DIR / args.project
    if not workdir.is_dir():
        sys.exit(f"No existe el proyecto {workdir}")
    runtime = DockerRuntime(workdir, policy)
    started = runtime.ensure()
    try:
        asyncio.run(_serve(runtime, args.port, args.listen, args.command))
    except KeyboardInterrupt:
        pass
    finally:
        if started:
            runtime.stop()


if __name__ == "__main__":
    main()
