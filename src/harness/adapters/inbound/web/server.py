"""API + panel web (React, en ``frontend/``) de Factorie-IA: flujo de agentes en vivo y envío de tareas.

    uv run harness-web            # http://127.0.0.1:8765
    uv run harness-web --port 9000 --host 0.0.0.0

La lectura (ejecuciones, eventos, archivos) funciona sin API key: solo lee ``data/harness.db``.
Enviar tareas carga el agente la primera vez que se usa.
"""

import argparse
import asyncio
import json
import os
import threading
import time
import traceback
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from harness.config.settings import GENERATED_PROJECTS_DIR, PROJECT_ROOT
from harness.memory.manager import MemoryManager
from harness.observability.store import FlowEventStore

# Build de React (frontend/): `cd frontend && npm install && npm run build`.
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
DB_PATH = PROJECT_ROOT / "data" / "harness.db"
WEB_CONVERSATION = "web"
IGNORED_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "dist", "build", ".next"}

store = FlowEventStore(DB_PATH)
memory = MemoryManager(DB_PATH)


class WebSession:
    """Estado de las conversaciones lanzadas desde la web (una tarea a la vez por clave)."""

    def __init__(self):
        self._service = None
        self._lock = threading.Lock()
        self.state: dict[str, dict] = {}

    def _get_service(self):
        if self._service is None:
            from harness.aplication.services.submit_task import SubmitTask

            self._service = SubmitTask()
        return self._service

    def status(self, key: str) -> dict:
        state = self.state.get(key, {})
        project = None
        try:
            project = self._service.current_project(key) if self._service else None
        except Exception:
            pass
        if project is None:
            execution = memory.get_conversation(key)
            project = execution.project_name if execution else None
        pinned = self._service.pinned_projects.get(key) if self._service else None
        return {
            "conversation_key": key,
            "busy": state.get("busy", False),
            "execution_id": state.get("execution_id") or self._execution_id(key),
            "project": pinned or project,
            "pending": state.get("pending"),
            "last_response": state.get("last_response"),
            "last_error": state.get("last_error"),
        }

    @staticmethod
    def _execution_id(key: str) -> str | None:
        execution = memory.get_conversation(key)
        return execution.execution_id if execution else None

    def _start(self, key: str, job) -> None:
        with self._lock:
            state = self.state.setdefault(key, {})
            if state.get("busy"):
                raise RuntimeError("El agente ya está trabajando en esta conversación.")
            state.update(busy=True, last_error=None)

        def run():
            try:
                service = self._get_service()
                result = job(service)
                state.update(
                    execution_id=result.execution_id,
                    last_response=result.response,
                    pending=(
                        {"interrupt_id": result.interrupt_id, "question": result.response}
                        if result.interrupted
                        else None
                    ),
                )
            except Exception as error:
                state["last_error"] = f"{type(error).__name__}: {error}"
                traceback.print_exc()
            finally:
                state["busy"] = False

        threading.Thread(target=run, daemon=True, name=f"factorie-{key}").start()

    def send(self, key: str, text: str) -> None:
        self._start(key, lambda service: service.submit(text, key))

    def reply(self, key: str, text: str) -> None:
        pending = self.state.get(key, {}).get("pending")
        if not pending:
            raise RuntimeError("No hay ninguna pregunta del agente pendiente.")
        execution_id = self.state[key]["execution_id"]

        def job(service):
            self.state[key]["pending"] = None
            return service.resume(execution_id, pending["interrupt_id"], text)

        self._start(key, job)

    def reset(self, key: str) -> None:
        if self.state.get(key, {}).get("busy"):
            raise RuntimeError("Espera a que el agente termine.")
        self._get_service().reset(key)
        self.state.pop(key, None)

    def select_project(self, key: str, name: str) -> str:
        if self.state.get(key, {}).get("busy"):
            raise RuntimeError("Espera a que el agente termine.")
        name = self._get_service().select_project(name, key)
        self.state.pop(key, None)
        return name


web = WebSession()


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


async def index(request: Request):
    page = FRONTEND_DIST / "index.html"
    if not page.exists():
        return HTMLResponse(
            "<h1>Falta compilar el panel</h1><p>Ejecuta <code>cd frontend &amp;&amp; npm install "
            "&amp;&amp; npm run build</code>, o usa <code>npm run dev</code> en desarrollo.</p>",
            status_code=503,
        )
    return FileResponse(page)


async def overview(request: Request):
    summaries = await asyncio.to_thread(store.summaries)
    executions = await asyncio.to_thread(memory.list_executions)
    items = []
    for execution in executions:
        summary = summaries.get(execution["execution_id"], {})
        items.append(
            {
                **execution,
                "events": summary.get("events", 0),
                "errors": summary.get("errors", 0) or 0,
                "agents": summary.get("agents", 0),
                "first_ts": summary.get("first_ts"),
                "last_ts": summary.get("last_ts"),
                "state": summary.get("state", "idle" if not summary else "done"),
            }
        )
    items.sort(key=lambda item: item["last_ts"] or 0, reverse=True)
    return JSONResponse(
        {
            "executions": items,
            "model": os.environ.get("HARNESS_MODEL_LABEL", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
            "last_event_id": await asyncio.to_thread(store.last_id),
            "web": web.status(WEB_CONVERSATION),
        }
    )


async def execution_events(request: Request):
    execution_id = request.path_params["execution_id"]
    after = int(request.query_params.get("after", 0))
    events = await asyncio.to_thread(store.for_execution, execution_id, after)
    return JSONResponse({"events": events})


async def execution_files(request: Request):
    execution = memory.get_execution(request.path_params["execution_id"])
    if execution is None:
        return _error("Ejecución no encontrada", 404)
    root = Path(execution.workdir)
    if not root.exists():
        return JSONResponse({"root": str(root), "files": [], "missing": True})

    def walk():
        files = []
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root)
            if any(part in IGNORED_DIRS for part in relative.parts) or not path.is_file():
                continue
            stat = path.stat()
            files.append({"path": str(relative), "size": stat.st_size, "mtime": stat.st_mtime})
            if len(files) >= 800:
                break
        return files

    return JSONResponse({"root": str(root), "files": await asyncio.to_thread(walk)})


async def file_content(request: Request):
    execution = memory.get_execution(request.path_params["execution_id"])
    if execution is None:
        return _error("Ejecución no encontrada", 404)
    root = Path(execution.workdir).resolve()
    target = (root / request.query_params.get("path", "")).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return _error("Archivo no válido", 404)
    if target.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}:
        return FileResponse(target)
    data = target.read_bytes()[:200_000]
    return JSONResponse({"path": str(target.relative_to(root)), "content": data.decode("utf-8", "replace")})


async def stream(request: Request):
    """Server-Sent Events con todos los eventos nuevos (de cualquier proceso que use la misma DB)."""
    after = int(request.query_params.get("after", 0)) or await asyncio.to_thread(store.last_id)

    async def generator():
        nonlocal after
        last_status = None
        last_ping = time.time()
        yield "retry: 2000\n\n"
        while not await request.is_disconnected():
            events = await asyncio.to_thread(store.since, after)
            for event in events:
                after = event["id"]
                yield f"event: flow\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            status = web.status(WEB_CONVERSATION)
            if status != last_status:
                last_status = status
                yield f"event: web\ndata: {json.dumps(status, ensure_ascii=False)}\n\n"
            if time.time() - last_ping > 15:
                last_ping = time.time()
                yield ": ping\n\n"
            await asyncio.sleep(0.4 if events else 0.6)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _json(request: Request) -> dict:
    try:
        return await request.json()
    except Exception:
        return {}


async def post_message(request: Request):
    body = await _json(request)
    text = (body.get("text") or "").strip()
    if not text:
        return _error("Escribe una tarea.")
    try:
        web.send(WEB_CONVERSATION, text)
    except RuntimeError as error:
        return _error(str(error), 409)
    return JSONResponse(web.status(WEB_CONVERSATION), status_code=202)


async def post_reply(request: Request):
    body = await _json(request)
    text = (body.get("text") or "").strip()
    if not text:
        return _error("Escribe una respuesta.")
    try:
        web.reply(WEB_CONVERSATION, text)
    except RuntimeError as error:
        return _error(str(error), 409)
    return JSONResponse(web.status(WEB_CONVERSATION), status_code=202)


async def post_reset(request: Request):
    try:
        await asyncio.to_thread(web.reset, WEB_CONVERSATION)
    except Exception as error:
        return _error(str(error), 409)
    return JSONResponse(web.status(WEB_CONVERSATION))


async def post_project(request: Request):
    body = await _json(request)
    try:
        name = await asyncio.to_thread(web.select_project, WEB_CONVERSATION, body.get("name") or "")
    except Exception as error:
        return _error(str(error), 409)
    return JSONResponse({**web.status(WEB_CONVERSATION), "project": name})


async def web_status(request: Request):
    return JSONResponse(web.status(WEB_CONVERSATION))


app = Starlette(
    routes=[
        Route("/", index),
        Route("/api/overview", overview),
        Route("/api/stream", stream),
        Route("/api/executions/{execution_id}/events", execution_events),
        Route("/api/executions/{execution_id}/files", execution_files),
        Route("/api/executions/{execution_id}/file", file_content),
        Route("/api/web", web_status),
        Route("/api/web/message", post_message, methods=["POST"]),
        Route("/api/web/reply", post_reply, methods=["POST"]),
        Route("/api/web/reset", post_reset, methods=["POST"]),
        Route("/api/web/project", post_project, methods=["POST"]),
        Mount(
            "/assets",
            StaticFiles(directory=FRONTEND_DIST / "assets", check_dir=False),
            name="assets",
        ),
    ]
)


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="Panel web de Factorie-IA")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    GENERATED_PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Factorie-IA · panel en http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
