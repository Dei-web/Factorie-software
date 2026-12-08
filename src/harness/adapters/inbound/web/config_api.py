"""Endpoints de configuración: modelo, prompt, reglas, tools, MCP, hooks y terminal."""

import asyncio
import os

import httpx
from dotenv import load_dotenv
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from harness.config.agent_config import (
    ENV_PATH,
    FactorieConfig,
    McpServer,
    load_config,
    save_config,
    set_env_value,
)
from harness.execution.policy import DEFAULT_DOMAINS, RuntimePolicy

# Catálogo de tools que el panel muestra con su descripción.
BUILTIN_TOOLS = [
    {"id": "shell", "label": "shell", "description": "Ejecuta comandos en la terminal del proyecto (sujeto a la política de terminal)."},
    {"id": "read", "label": "read", "description": "Lee archivos y lista directorios."},
    {"id": "write", "label": "write", "description": "Crea o sobrescribe archivos."},
    {"id": "edit", "label": "edit", "description": "Reemplaza texto exacto dentro de un archivo."},
    {"id": "subagent", "label": "subagent", "description": "Delega una subtarea a un agente hijo con su propio contexto."},
    {"id": "web_fetch", "label": "web_fetch", "description": "Descarga y lee páginas web."},
    {"id": "handoff_to_user", "label": "handoff_to_user", "description": "Pausa y le pregunta algo al usuario."},
    {"id": "screenshot", "label": "screenshot", "description": "Captura una página web o HTML del proyecto para revisarla."},
    {"id": "server_check", "label": "server_check", "description": "Arranca un servidor, comprueba que responde y lo apaga."},
]

SPECIALIST_TOOL_CATALOG = [
    {"id": "shell", "label": "shell"},
    {"id": "read", "label": "read"},
    {"id": "write", "label": "write"},
    {"id": "edit", "label": "edit"},
    {"id": "web_fetch", "label": "web_fetch"},
    {"id": "screenshot", "label": "screenshot"},
    {"id": "server_check", "label": "server_check"},
    {"id": "handoff_to_user", "label": "preguntar al usuario"},
    {"id": "command_tools", "label": "tools de comando"},
    {"id": "mcp", "label": "MCP"},
]

PROVIDERS = [
    {"id": "nvidia", "label": "NVIDIA", "base_url": "https://integrate.api.nvidia.com/v1", "api_key_env": "NVIDIA_API_KEY"},
    {"id": "openrouter", "label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "api_key_env": "OPENROUTER_API_KEY"},
    {"id": "openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1", "api_key_env": "OPENAI_API_KEY"},
    {"id": "groq", "label": "Groq", "base_url": "https://api.groq.com/openai/v1", "api_key_env": "GROQ_API_KEY"},
    {"id": "ollama", "label": "Ollama (local)", "base_url": "http://127.0.0.1:11434/v1", "api_key_env": "OLLAMA_API_KEY"},
]


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _key_status(env_name: str) -> bool:
    load_dotenv(ENV_PATH, override=True)
    return bool(os.environ.get(env_name))


async def get_config(request: Request):
    from harness.prompts.compact import COMPACT_ORCHESTRATOR, COMPACT_SPECIALIST_PROMPTS
    from harness.prompts.prompt_agent import AGENT_INSTRUCTIONS
    from harness.prompts.team import (
        DEFAULT_SPECIALIST_PROMPTS,
        DEFAULT_TEAM_ORCHESTRATOR,
        SPECIALIST_DESCRIPTIONS,
        SPECIALIST_LABELS,
    )

    config = load_config()
    return JSONResponse(
        {
            "config": config.model_dump(mode="json"),
            "defaults": {
                "instructions": AGENT_INSTRUCTIONS,
                "team_instructions": DEFAULT_TEAM_ORCHESTRATOR,
                "specialists": DEFAULT_SPECIALIST_PROMPTS,
                "team_instructions_compact": COMPACT_ORCHESTRATOR,
                "specialists_compact": COMPACT_SPECIALIST_PROMPTS,
            },
            "catalog": {
                "builtin_tools": BUILTIN_TOOLS,
                "providers": PROVIDERS,
                "default_domains": sorted(DEFAULT_DOMAINS),
                "specialist_tools": SPECIALIST_TOOL_CATALOG,
                "specialists": [
                    {"id": key, "label": SPECIALIST_LABELS[key], "description": SPECIALIST_DESCRIPTIONS[key]}
                    for key in SPECIALIST_LABELS
                ],
            },
            "api_key_set": _key_status(config.model.api_key_env),
        }
    )


async def put_config(request: Request):
    try:
        body = await request.json()
        config = FactorieConfig.model_validate(body.get("config", body))
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        return _error(f"Configuración inválida en {where}: {first['msg']}")
    except Exception as error:
        return _error(f"JSON inválido: {error}")
    names = [t.name for t in config.command_tools] + [b["id"] for b in BUILTIN_TOOLS]
    if len(names) != len(set(names)):
        return _error("Hay tools con nombres repetidos.")
    save_config(config)
    return JSONResponse(
        {"config": config.model_dump(mode="json"), "api_key_set": _key_status(config.model.api_key_env)}
    )


async def allow_domain(request: Request):
    """Añade un dominio bloqueado a la lista de la red controlada."""
    body = await request.json()
    config = load_config()
    policy = config.sandbox.model_dump()
    policy["allowed_domains"].append(str(body.get("domain", "")))
    try:
        config.sandbox = RuntimePolicy.model_validate(policy)
    except ValidationError as error:
        return _error(error.errors()[0]["msg"])
    save_config(config)
    return JSONResponse({"allowed_domains": config.sandbox.allowed_domains})


async def post_api_key(request: Request):
    body = await request.json()
    try:
        set_env_value(str(body.get("env", "")), str(body.get("value", "")).strip())
    except ValueError as error:
        return _error(str(error))
    return JSONResponse({"ok": True})


async def list_models(request: Request):
    """Modelos disponibles en el proveedor (GET {base_url}/models)."""
    base_url = request.query_params.get("base_url") or load_config().model.base_url
    env_name = request.query_params.get("api_key_env") or load_config().model.api_key_env
    load_dotenv(ENV_PATH, override=True)
    key = os.environ.get(env_name, "")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(base_url.rstrip("/") + "/models", headers=headers)
            response.raise_for_status()
            payload = response.json()
    except Exception as error:
        return _error(f"No se pudo listar los modelos: {error}", 502)
    items = payload.get("data", payload if isinstance(payload, list) else [])
    models = sorted({str(m.get("id")) for m in items if isinstance(m, dict) and m.get("id")})
    return JSONResponse({"models": models})


async def test_mcp(request: Request):
    from harness.mcps.configured import list_server_tools

    try:
        server = McpServer.model_validate(await request.json())
        tools = await asyncio.wait_for(asyncio.to_thread(list_server_tools, server), timeout=150)
    except Exception as error:
        return _error(f"{type(error).__name__}: {error}", 502)
    return JSONResponse({"tools": tools})


async def test_terminal(request: Request):
    from harness.policies.hooks import evaluate_command

    body = await request.json()
    config = FactorieConfig.model_validate(body["config"]) if body.get("config") else load_config()
    action, rule = evaluate_command(config.terminal, str(body.get("command", "")))
    return JSONResponse({"action": action, "rule": rule.model_dump() if rule else None})


async def test_route(request: Request):
    """Vista previa del modo auto para una tarea (solo reglas, sin llamar al modelo)."""
    from pathlib import Path

    from harness.routing import score_task

    body = await request.json()
    config = FactorieConfig.model_validate(body["config"]) if body.get("config") else load_config()
    routing = config.team.routing
    # Como proyecto nuevo (carpeta vacía), que es cuando se decide el modo.
    score, signals = score_task(str(body.get("task", "")), Path("/nonexistent-factorie-preview"))
    if score >= routing.team_threshold:
        decision = "team"
    elif score <= routing.single_threshold:
        decision = "single"
    else:
        decision = "doubtful"
    return JSONResponse({"score": score, "signals": signals, "decision": decision})


routes = [
    Route("/api/config", get_config),
    Route("/api/config", put_config, methods=["PUT"]),
    Route("/api/config/allow-domain", allow_domain, methods=["POST"]),
    Route("/api/config/api-key", post_api_key, methods=["POST"]),
    Route("/api/config/models", list_models),
    Route("/api/config/mcp-test", test_mcp, methods=["POST"]),
    Route("/api/config/terminal-test", test_terminal, methods=["POST"]),
    Route("/api/config/route-test", test_route, methods=["POST"]),
]
