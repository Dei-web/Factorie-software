"""Protege la API del panel, que no tiene contraseña, de otras páginas abiertas en el navegador.

Importa sobre todo por la vista previa: la app generada corre en ``localhost`` con JavaScript que no
es de confianza y, sin esto, podría lanzar tareas o cambiar los permisos de su propio contenedor.
"""

import ipaddress
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse


def _hostname(host: str) -> str:
    try:
        return urlsplit(f"//{host}").hostname or ""
    except ValueError:
        return ""


class LocalOnlyGuard:
    def __init__(self, app, extra_hosts: set[str] = frozenset()):
        self.app = app
        self.hosts = {"localhost", *(host.lower() for host in extra_hosts)}

    def _rejection(self, scope) -> str | None:
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        name = _hostname(host)
        if name not in self.hosts:
            # Un dominio ajeno que resuelve a esta máquina (DNS rebinding). Una IP no puede serlo.
            try:
                ipaddress.ip_address(name)
            except ValueError:
                return "Host no permitido"
        if scope["path"].startswith("/api"):
            site = headers.get("sec-fetch-site")
            if site is not None:
                if site not in ("same-origin", "none"):
                    return "Petición de otro origen"
            elif (origin := headers.get("origin")) is not None and urlsplit(origin).netloc != host:
                return "Petición de otro origen"
        return None

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and (reason := self._rejection(scope)):
            await JSONResponse({"error": reason}, status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)
