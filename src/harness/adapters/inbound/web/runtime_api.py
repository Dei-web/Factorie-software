"""Endpoints del entorno de un proyecto: su máquina, su Docker Compose y la app lanzada desde el panel."""

import asyncio
import json
import subprocess
from collections.abc import Callable
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from harness.config.agent_config import load_config
from harness.execution.preview import PreviewManager, suggest_command
from harness.memory.manager import MemoryManager
from harness.tools.workdir_sandbox import clean_env
from harness.verification.compose import NAMES as COMPOSE_NAMES


def compose_file(workdir: Path) -> Path | None:
    return next((workdir / name for name in COMPOSE_NAMES if (workdir / name).is_file()), None)


def compose(workdir: Path, *args: str, timeout: float = 30) -> subprocess.CompletedProcess[str]:
    file = compose_file(workdir)
    if file is None:
        raise RuntimeError("El proyecto no tiene Docker Compose.")
    return subprocess.run(
        ["docker", "compose", "-f", file.name, *args], cwd=workdir, env=clean_env(), stdin=subprocess.DEVNULL,
        capture_output=True, text=True, errors="replace", timeout=timeout,
    )


def compose_services(workdir: Path) -> list[dict] | None:
    """Servicios del Compose del proyecto con su estado y puertos publicados (None si no tiene Compose)."""
    if compose_file(workdir) is None:
        return None
    result = compose(workdir, "ps", "-a", "--format", "json")
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "No se pudo consultar Docker Compose.")
    services = []
    for line in result.stdout.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        for entry in item if isinstance(item, list) else [item]:
            ports = sorted({p["PublishedPort"] for p in entry.get("Publishers") or [] if p.get("PublishedPort")})
            services.append({
                "service": entry.get("Service"), "state": entry.get("State"), "status": entry.get("Status"),
                "health": entry.get("Health") or "", "ports": ports,
            })
    return sorted(services, key=lambda s: s["service"] or "")


class RuntimeApi:
    def __init__(self, memory: MemoryManager, web_status: Callable[[], dict]):
        self.memory = memory
        self.web_status = web_status
        self.previews = PreviewManager()
        base = "/api/executions/{execution_id}/runtime"
        self.routes = [
            Route(base, self._endpoint(self._status)),
            Route(base + "/run", self._endpoint(self._run), methods=["POST"]),
            Route(base + "/stop-app", self._endpoint(self._stop_app), methods=["POST"]),
            Route(base + "/compose-up", self._endpoint(self._compose_up), methods=["POST"]),
            Route(base + "/compose-down", self._endpoint(self._compose_down), methods=["POST"]),
        ]

    def _endpoint(self, handler):
        async def endpoint(request: Request) -> JSONResponse:
            execution = await asyncio.to_thread(self.memory.get_execution, request.path_params["execution_id"])
            if execution is None:
                return JSONResponse({"error": "Ejecución no encontrada"}, status_code=404)
            try:
                return JSONResponse(await handler(request, Path(execution.workdir)))
            except (RuntimeError, ValueError) as error:
                return JSONResponse({"error": str(error)}, status_code=409)
            except subprocess.TimeoutExpired:
                return JSONResponse({"error": "Docker tarda demasiado en responder."}, status_code=504)

        return endpoint

    async def _agent_busy(self, workdir: Path) -> bool:
        """¿El agente del panel está trabajando en este proyecto?"""
        status = await asyncio.to_thread(self.web_status)
        if not status["busy"] or not status["execution_id"]:
            return False
        execution = await asyncio.to_thread(self.memory.get_execution, status["execution_id"])
        return execution is not None and Path(execution.workdir) == workdir

    async def _require_idle(self, workdir: Path) -> None:
        if await self._agent_busy(workdir):
            raise RuntimeError("El agente está trabajando en este proyecto: espera a que termine o detenlo.")

    @staticmethod
    def _require_folder(workdir: Path) -> None:
        if not workdir.is_dir():
            raise RuntimeError("La carpeta del proyecto ya no existe.")

    # ------------------------------------------------------------------------ lectura
    async def _status(self, request: Request, workdir: Path) -> dict:
        missing = not workdir.is_dir()
        services, compose_error = None, ""
        if not missing:
            try:
                services = await asyncio.to_thread(compose_services, workdir)
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
                compose_error = str(error)
        return {
            "machine": load_config().machine.kind,
            "workdir": str(workdir),
            "missing_folder": missing,
            "agent_busy": await self._agent_busy(workdir),
            "compose": services,
            "compose_error": compose_error,
            "suggestion": None if missing else await asyncio.to_thread(suggest_command, workdir),
            "app": self.previews.describe(workdir),
        }

    # ----------------------------------------------------------------------- acciones
    async def _run(self, request: Request, workdir: Path) -> dict:
        body = await request.json()
        command, port = str(body.get("command") or "").strip(), int(body.get("port") or 0)
        if not command:
            raise ValueError("Escribe el comando que arranca la app.")
        if not 1 <= port <= 65535:
            raise ValueError("Puerto no válido.")
        self._require_folder(workdir)
        await self.previews.start(workdir, load_config().machine, command, port)
        return await self._status(request, workdir)

    async def _stop_app(self, request: Request, workdir: Path) -> dict:
        await self.previews.stop(workdir)
        return await self._status(request, workdir)

    async def _compose_up(self, request: Request, workdir: Path) -> dict:
        self._require_folder(workdir)
        await self._require_idle(workdir)
        result = await asyncio.to_thread(compose, workdir, "up", "-d", "--build", timeout=1800)
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).strip()[-3000:] or "No se pudo levantar.")
        return await self._status(request, workdir)

    async def _compose_down(self, request: Request, workdir: Path) -> dict:
        self._require_folder(workdir)
        await self._require_idle(workdir)
        # Sin `-v`: los datos del proyecto se conservan.
        result = await asyncio.to_thread(compose, workdir, "down", timeout=300)
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).strip()[-3000:] or "No se pudo parar.")
        return await self._status(request, workdir)
