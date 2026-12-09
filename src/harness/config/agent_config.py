"""Configuración editable del agente (modelo, prompt, reglas, tools, MCP, hooks, terminal).

Vive en ``data/factorie_config.json`` y se edita desde el panel web. El harness la lee cada
vez que crea un agente; las conversaciones abiertas se reconstruyen solas al cambiarla
(conservan su historial porque la sesión está en disco).
"""

import json
import os
import tempfile
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from harness.config.settings import PROJECT_ROOT
from harness.execution.policy import RuntimePolicy

CONFIG_PATH = PROJECT_ROOT / "data" / "factorie_config.json"
ENV_PATH = PROJECT_ROOT / ".env"

ShellAction = Literal["allow", "ask", "deny"]


class ModelConfig(BaseModel):
    """Modelo compatible con la API de OpenAI (NVIDIA, OpenRouter, Ollama, OpenAI, Groq…)."""

    base_url: str = "https://integrate.api.nvidia.com/v1"
    model_id: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    api_key_env: str = "NVIDIA_API_KEY"
    temperature: float = 0.3
    max_tokens: int = 16384
    context_window: int = 128_000
    reasoning_effort: str | None = "none"
    extra_params: dict = Field(default_factory=dict)


class BuiltinTools(BaseModel):
    """Tools del harness y del proyecto que el orquestador tiene disponibles."""

    shell: bool = True
    read: bool = True
    write: bool = True
    edit: bool = True
    # Apagado por defecto: para delegar está el modo equipo, y su esquema (~420 tokens) se
    # reenviaría en cada llamada del agente único sin usarse casi nunca.
    subagent: bool = False
    web_fetch: bool = False
    handoff_to_user: bool = True
    screenshot: bool = True
    server_check: bool = True
    subagent_max_depth: int = 1


class AgentSettings(BaseModel):
    # None = usar el prompt por defecto del código (prompts/prompt_agent.py).
    instructions: str | None = None
    tools: BuiltinTools = Field(default_factory=BuiltinTools)


class Rule(BaseModel):
    text: str
    enabled: bool = True


class ShellRule(BaseModel):
    """Patrón estilo glob sobre el comando completo: ``git push*``, ``*rm -rf*``, ``npm *``."""

    pattern: str
    action: ShellAction = "ask"
    note: str = ""


class TerminalPolicy(BaseModel):
    default_action: ShellAction = "allow"
    rules: list[ShellRule] = Field(
        default_factory=lambda: [
            ShellRule(pattern="*sudo *", action="deny", note="Nunca con privilegios de root"),
            ShellRule(pattern="*rm -rf /*", action="deny", note="Borrado fuera del proyecto"),
            ShellRule(pattern="*git push*", action="ask", note="Publicar cambios"),
            # En modo local, Docker es el del usuario y tiene también sus otros proyectos.
            ShellRule(pattern="*docker*prune*", action="ask", note="Borra datos de Docker de otros proyectos"),
            ShellRule(pattern="*docker volume rm*", action="ask", note="Borra una base de datos"),
            ShellRule(pattern="*docker rm *", action="ask", note="Borra contenedores"),
            ShellRule(pattern="*docker stop *", action="ask", note="Para contenedores"),
            ShellRule(pattern="*docker kill *", action="ask", note="Para contenedores"),
        ]
    )


class ToolParam(BaseModel):
    name: str
    description: str = ""
    type: Literal["string", "integer", "number", "boolean"] = "string"
    required: bool = True


class CommandTool(BaseModel):
    """Tool definida desde el panel: un comando de terminal con parámetros ``{nombre}``."""

    name: str
    description: str
    command: str
    params: list[ToolParam] = Field(default_factory=list)
    timeout: int = 120
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        import re

        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", value):
            raise ValueError("El nombre de la tool solo admite letras, números, _ y -")
        return value


class McpServer(BaseModel):
    name: str
    transport: Literal["stdio", "http", "sse"] = "stdio"
    command: str = ""
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    # Dónde corre un servidor stdio en modo Docker. "container": junto al proyecto, que podría leer
    # su `env` · "host": en tu máquina y SIN aislamiento, para servidores de confianza con tokens.
    location: Literal["container", "host"] = "container"


class HookRule(BaseModel):
    """Regla que se ejecuta alrededor de las tools.

    - before_tool + block: cancela la tool y le devuelve ``message`` al agente.
    - before_tool + ask:   pausa y pide aprobación en el panel/CLI.
    - after_tool + run_command: ejecuta ``command`` en el proyecto y añade la salida al
      resultado de la tool (p. ej. un linter después de cada ``edit``).
    - after_tool + note: añade ``message`` al resultado (un recordatorio para el agente).
    """

    name: str
    enabled: bool = True
    event: Literal["before_tool", "after_tool"] = "after_tool"
    tool: str = "*"  # glob sobre el nombre de la tool
    match: str = ""  # regex opcional sobre la entrada de la tool (JSON)
    action: Literal["block", "ask", "run_command", "note"] = "note"
    message: str = ""
    command: str = ""
    only_on_error: bool = False


# Tools que se le pueden dar a un especialista. "command_tools" y "mcp" agrupan las tools de
# comando y los servidores MCP configurados.
SPECIALIST_TOOLS = (
    "shell", "read", "write", "edit", "web_fetch",
    "screenshot", "server_check", "handoff_to_user", "command_tools", "mcp",
)

SPECIALIST_IDS = ("spec_writer", "ux_ui_agent", "coding_agent", "testing_agent")


class SpecialistConfig(BaseModel):
    enabled: bool = True
    # None = prompt por defecto del código (prompts/) + apéndice del entorno.
    instructions: str | None = None
    tools: list[str] = Field(default_factory=list)
    # None = el mismo modelo que el orquestador.
    model_id: str | None = None

    @field_validator("tools")
    @classmethod
    def _known_tools(cls, value: list[str]) -> list[str]:
        unknown = [t for t in value if t not in SPECIALIST_TOOLS]
        if unknown:
            raise ValueError(f"Tools desconocidas: {unknown}")
        return value


def _default_specialists() -> dict[str, SpecialistConfig]:
    return {
        "spec_writer": SpecialistConfig(tools=["read", "write", "edit", "shell", "handoff_to_user"]),
        "ux_ui_agent": SpecialistConfig(tools=["read", "write", "edit", "screenshot"]),
        "coding_agent": SpecialistConfig(
            tools=["shell", "read", "write", "edit", "server_check", "screenshot", "command_tools", "mcp"]
        ),
        "testing_agent": SpecialistConfig(
            tools=["shell", "read", "write", "edit", "server_check", "screenshot", "command_tools", "mcp"]
        ),
    }


class RoutingConfig(BaseModel):
    """Modo «auto»: decide por tarea si merece el equipo (ver harness/routing.py)."""

    # Puntuación desde la que se usa el equipo; hasta `single_threshold`, agente único.
    team_threshold: int = 5
    single_threshold: int = 2
    # En los casos dudosos (entre ambos umbrales), una llamada mínima al modelo decide.
    # Si está apagado, los dudosos van a agente único (lo más barato).
    llm_for_doubtful: bool = True


class TeamConfig(BaseModel):
    """Modo de trabajo: un agente que lo hace todo, un orquestador que delega en especialistas,
    o «auto»: se decide al empezar cada conversación según lo que pide la tarea."""

    mode: Literal["single", "team", "auto"] = "auto"
    routing: RoutingConfig = Field(default_factory=RoutingConfig)
    # Prompt del orquestador en modo equipo (None = prompts/prompt_orchester.py + apéndice).
    instructions: str | None = None
    specialists: dict[str, SpecialistConfig] = Field(default_factory=_default_specialists)

    @field_validator("specialists")
    @classmethod
    def _complete(cls, value: dict[str, SpecialistConfig]) -> dict[str, SpecialistConfig]:
        unknown = [k for k in value if k not in SPECIALIST_IDS]
        if unknown:
            raise ValueError(f"Especialistas desconocidos: {unknown}")
        defaults = _default_specialists()
        return {key: value.get(key, defaults[key]) for key in SPECIALIST_IDS}


class OptimizationConfig(BaseModel):
    """Técnicas de ahorro de tokens."""

    # "compact": prompts cortos en español para el equipo · "full": los prompts originales largos.
    prompt_style: Literal["compact", "full"] = "compact"
    # "saver": recorta resultados grandes de tools y aparta los antiguos (recuperables con
    # retrieve_context) · "standard": el comportamiento por defecto de Strands.
    context_strategy: Literal["saver", "standard"] = "saver"
    # Tokens (entrada + salida) por petición del usuario, sumando todos los agentes. 0 = sin límite.
    # Por defecto, un tope de seguridad: un proyecto grande cabe, un bucle de una hora no.
    token_budget: int = 10_000_000
    # Lista de tareas (`todo_write`). "auto": solo donde compensa —orquestador del equipo y
    # agente único con tareas de varios pasos—; los especialistas ya reciben una tarea acotada.
    todos: Literal["auto", "always", "never"] = "auto"


class VerificationConfig(BaseModel):
    """Comprobación que ejecuta el harness cuando el agente da por terminada una tarea."""

    enabled: bool = True
    # Veces que se devuelven los fallos al equipo antes de entregar el proyecto como «no terminado».
    max_fix_rounds: int = Field(default=5, ge=0, le=10)


# En modo "auto", el agente único usa `todo_write` desde esta puntuación de la tarea (routing.py).
TODOS_MIN_SCORE = 3


class FactorieConfig(BaseModel):
    model: ModelConfig = Field(default_factory=ModelConfig)
    optimization: OptimizationConfig = Field(default_factory=OptimizationConfig)
    verification: VerificationConfig = Field(default_factory=VerificationConfig)
    team: TeamConfig = Field(default_factory=TeamConfig)
    orchestrator: AgentSettings = Field(default_factory=AgentSettings)
    rules: list[Rule] = Field(default_factory=list)
    terminal: TerminalPolicy = Field(default_factory=TerminalPolicy)
    sandbox: RuntimePolicy = Field(default_factory=RuntimePolicy)
    command_tools: list[CommandTool] = Field(default_factory=list)
    mcp_servers: list[McpServer] = Field(default_factory=list)
    hooks: list[HookRule] = Field(default_factory=list)


def load_config() -> FactorieConfig:
    if CONFIG_PATH.exists():
        try:
            return FactorieConfig.model_validate_json(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            # Un JSON roto no debe tumbar el harness: se usan los valores por defecto.
            pass
    return FactorieConfig()


def save_config(config: FactorieConfig) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config.model_dump(mode="json"), ensure_ascii=False, indent=2)
    fd, tmp = tempfile.mkstemp(dir=CONFIG_PATH.parent, prefix=".factorie_config.", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(payload)
    os.replace(tmp, CONFIG_PATH)


def config_version() -> float:
    """Cambia cada vez que se guarda la configuración (sirve para invalidar agentes en caché)."""
    try:
        return CONFIG_PATH.stat().st_mtime
    except FileNotFoundError:
        return 0.0


def set_env_value(name: str, value: str) -> None:
    """Guarda una variable (p. ej. una API key) en ``.env`` y en el entorno del proceso."""
    import re

    if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", name):
        raise ValueError("Nombre de variable inválido (usa MAYÚSCULAS_Y_GUIONES_BAJOS)")
    lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    entry = f"{name}={value}"
    for i, line in enumerate(lines):
        if line.split("=", 1)[0].strip() == name:
            lines[i] = entry
            break
    else:
        lines.append(entry)
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(ENV_PATH, 0o600)
    os.environ[name] = value
