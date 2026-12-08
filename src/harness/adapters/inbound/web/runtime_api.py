"""Endpoints del entorno de un proyecto: estado del contenedor, ejecutar la app, parar y recrear."""

import asyncio
import subprocess
from collections.abc import Callable
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from harness.config.agent_config import load_config
from harness.execution.preview import PreviewManager, suggest_command
from harness.execution.runtime import DockerRuntime, blocked_domains, recreate_container, stop_container
from harness.memory.manager import MemoryManager


class RuntimeApi:
    def __init__(self, memory: MemoryManager, web_status: Callable[[], dict]):
        self.memory = memory
        self.web_status = web_status
        self.previews = PreviewManager()
        base = "/api/executions/{execution_id}/runtime"
        self.routes = [
            Route(base, self._endpoint(self._status)),
            Route(base + "/stats", self._endpoint(self._stats)),
            Route(base + "/run", self._endpoint(self._run), methods=["POST"]),
            Route(base + "/stop-app", self._endpoint(self._stop_app), methods=["POST"]),
            Route(base + "/stop", self._endpoint(self._stop), methods=["POST"]),
            Route(base + "/recreate", self._endpoint(self._recreate), methods=["POST"]),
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

    @staticmethod
    def _policy(workdir: Path):
        policy = load_config().sandbox
        if policy.mode != "docker":
            raise RuntimeError("El modo local no usa contenedores.")
        if not workdir.is_dir():
            raise RuntimeError("La carpeta del proyecto ya no existe.")
        return policy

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

    # ------------------------------------------------------------------------ lectura
    async def _status(self, request: Request, workdir: Path) -> dict:
        policy = load_config().sandbox
        result = {"mode": policy.mode, "policy": policy.model_dump(mode="json")}
        if policy.mode != "docker":
            return result
        runtime = DockerRuntime(workdir, policy)
        status, blocked, suggestion = await asyncio.gather(
            asyncio.to_thread(runtime.status),
            asyncio.to_thread(blocked_domains, policy),
            asyncio.to_thread(suggest_command, workdir),
        )
        return {
            **result,
            **status,
            "container": runtime.container,
            "missing_folder": not workdir.is_dir(),
            "agent_busy": await self._agent_busy(workdir),
            "blocked": blocked,
            "suggestion": suggestion,
            "app": self.previews.describe(workdir),
        }

    async def _stats(self, request: Request, workdir: Path) -> dict:
        runtime = DockerRuntime(workdir, self._policy(workdir))
        return {"stats": await asyncio.to_thread(runtime.stats)}

    # ----------------------------------------------------------------------- acciones
    async def _run(self, request: Request, workdir: Path) -> dict:
        body = await request.json()
        command, port = str(body.get("command") or "").strip(), int(body.get("port") or 0)
        if not command:
            raise ValueError("Escribe el comando que arranca la app.")
        if not 1 <= port <= 65535:
            raise ValueError("Puerto no válido.")
        policy = self._policy(workdir)
        # Con la política cambiada, arrancar recrearía el contenedor bajo los pies del agente.
        status = await asyncio.to_thread(DockerRuntime(workdir, policy).status)
        if status["outdated"]:
            await self._require_idle(workdir)
        await self.previews.start(workdir, policy, command, port)
        return await self._status(request, workdir)

    async def _stop_app(self, request: Request, workdir: Path) -> dict:
        await self.previews.stop(workdir)
        return await self._status(request, workdir)

    async def _stop(self, request: Request, workdir: Path) -> dict:
        await self._require_idle(workdir)
        await self.previews.stop(workdir)
        await asyncio.to_thread(stop_container, DockerRuntime(workdir, self._policy(workdir)))
        return await self._status(request, workdir)

    async def _recreate(self, request: Request, workdir: Path) -> dict:
        await self._require_idle(workdir)
        await self.previews.stop(workdir)
        await asyncio.to_thread(recreate_container, workdir, self._policy(workdir))
        return await self._status(request, workdir)
