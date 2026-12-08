"""API + panel web (React, en ``frontend/``) de Factorie-IA: flujo de agentes en vivo y envío de tareas.

    uv run harness-web            # http://127.0.0.1:8765
    uv run harness-web --port 9000 --host 0.0.0.0

La lectura (ejecuciones, eventos, archivos) funciona sin API key: solo lee PostgreSQL.
Enviar tareas carga el agente la primera vez que se usa.
"""

import argparse
import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    StreamingResponse,
)
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from harness.adapters.inbound.web import config_api
from harness.adapters.inbound.web.guard import LocalOnlyGuard
from harness.adapters.inbound.web.runtime_api import RuntimeApi
from harness.adapters.inbound.web.session import WebSession
from harness.config.agent_config import load_config
from harness.config.settings import GENERATED_PROJECTS_DIR, PROJECT_ROOT
from harness.domain.questions import asks_user
from harness.execution.runtime import stop_all
from harness.memory.database import database
from harness.memory.manager import MemoryManager
from harness.observability.store import FlowEventStore

# Build de React (frontend/): `cd frontend && npm install && npm run build`.
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
WEB_CONVERSATION = "web"
IGNORED_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "dist", "build", ".next"}

store = FlowEventStore(database)
memory = MemoryManager(database)


web = WebSession(memory)
runtime_api = RuntimeApi(memory, lambda: web.status(WEB_CONVERSATION))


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
    return FileResponse(page, headers={"X-Frame-Options": "DENY"})


async def overview(request: Request):
    summaries = await asyncio.to_thread(store.summaries)
    executions = await asyncio.to_thread(memory.list_executions)
    items = []
    for execution in executions:
        summary = summaries.get(execution["execution_id"], {})
        state = summary.get("state", "idle" if not summary else "done")
        # Terminó preguntando en el texto. Solo cuenta si la conversación sigue abierta.
        question = None
        if state == "done" and execution["conversation_key"] and asks_user(summary.get("response")):
            state, question = "waiting", summary["response"]
        items.append(
            {
                **execution,
                "events": summary.get("events", 0),
                "errors": summary.get("errors", 0) or 0,
                "agents": summary.get("agents", 0),
                "subagents": summary.get("subagents", 0) or 0,
                "tools": summary.get("tools", 0) or 0,
                "runs": summary.get("runs", 0) or 0,
                "title": summary.get("title"),
                "first_ts": summary.get("first_ts"),
                "last_ts": summary.get("last_ts"),
                "state": state,
                "question": question,
            }
        )
    items.sort(key=lambda item: item["last_ts"] or 0, reverse=True)
    return JSONResponse(
        {
            "executions": items,
            "model": load_config().model.model_id,
            "last_event_id": await asyncio.to_thread(store.last_id),
            "web": await asyncio.to_thread(web.status, WEB_CONVERSATION),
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
        # Un SVG del proyecto abierto como página no debe ejecutar scripts con el origen del panel.
        return FileResponse(target, headers={"Content-Security-Policy": "sandbox"})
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
            status = await asyncio.to_thread(web.status, WEB_CONVERSATION)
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
    try:
        web.reply(
            WEB_CONVERSATION,
            body.get("interrupt_id"),
            text=body.get("text"),
            approved=body.get("approved"),
            always=bool(body.get("always")),
        )
    except RuntimeError as error:
        return _error(str(error), 409)
    return JSONResponse(web.status(WEB_CONVERSATION), status_code=202)


async def post_stop(request: Request):
    try:
        await asyncio.to_thread(web.stop, WEB_CONVERSATION)
    except Exception as error:
        return _error(str(error), 409)
    return JSONResponse(web.status(WEB_CONVERSATION))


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


@asynccontextmanager
async def lifespan(app: Starlette):
    yield
    await runtime_api.previews.stop_all()
    # Con SIGTERM el proceso termina sin pasar por atexit.
    await asyncio.to_thread(stop_all)


app = Starlette(
    lifespan=lifespan,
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
        Route("/api/web/stop", post_stop, methods=["POST"]),
        *config_api.routes,
        *runtime_api.routes,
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
    uvicorn.run(LocalOnlyGuard(app, {args.host}), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
