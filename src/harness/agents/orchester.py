"""Construcción del agente principal según el modo configurado.

- ``single``: un agente de desarrollo que lo hace todo (shell, read, write, edit…).
- ``team``:   un orquestador que solo coordina (read, subagent, handoff_to_user, todo_write) y
  delega en especialistas — spec_writer, ux_ui_agent, coding_agent, testing_agent — cada uno con
  su prompt, sus tools y, opcionalmente, su propio modelo.

Las tareas en segundo plano de strands-harness están desactivadas: con ellas ``subagent`` vuelve al
instante, el orquestador sigue sin esperar el informe y las aprobaciones/preguntas del hijo no le
llegan como interrupción. Aquí cada delegación es síncrona.

Los especialistas se crean bajo demanda en cada llamada a ``subagent`` con el mismo sandbox del
proyecto y los mismos hooks (tracer + políticas de terminal), así el panel ve el flujo completo y
las reglas de terminal les aplican igual.
"""

from pathlib import Path

from strands.experimental.context_manager import Offload
from strands.vended_tools.handoff_to_user import handoff_to_user
from strands_harness import create_harness
from strands_harness.tools.subagent import (
    AgentSpec,
    Choice,
    Fixed,
    Inherit,
    Preset,
    make_subagent,
)

from harness.config.agent_config import FactorieConfig, load_config
from harness.config.models import build_model
from harness.execution.runtime import DockerRuntime, Runtime
from harness.mcps.configured import build_mcp_client
from harness.policies.hooks import PolicyHooks
from harness.policies.progress import ProgressGuard
from harness.policies.repetition import RetryOnLoop
from harness.prompts.prompt_agent import AGENT_INSTRUCTIONS
from harness.prompts.team import (
    SPECIALIST_DESCRIPTIONS,
    build_specialist_prompt,
    build_team_orchestrator_prompt,
)
from harness.tools.command_tools import make_command_tool
from harness.tools.screenshot import make_screenshot_tool
from harness.tools.server_check import make_server_check_tool
from harness.tools.verify_project import make_verify_project_tool

_BUILTIN_FILE_TOOLS = ("shell", "read", "write", "edit", "web_fetch")


def _active_rules(config: FactorieConfig) -> list[str]:
    return [r.text.strip() for r in config.rules if r.enabled and r.text.strip()]


def build_instructions(config: FactorieConfig, workdir: Path | None = None) -> str:
    """Prompt del modo agente único (el del panel o el por defecto), la carpeta del proyecto
    y las reglas activas."""
    instructions = config.orchestrator.instructions or AGENT_INSTRUCTIONS
    if workdir is not None:
        # El WORKDIR también va en el primer mensaje, pero ese puede perderse al compactar el
        # contexto; en el prompt de sistema está siempre.
        instructions += f"\n\n# Proyecto\nWORKDIR: `{workdir}`"
    rules = _active_rules(config)
    if rules:
        instructions += "\n\n# Reglas del usuario (obligatorias)\n" + "\n".join(f"- {r}" for r in rules)
    return instructions


# Estrategia de contexto «ahorro»: recorta resultados de tools grandes (>2500 tokens) a una vista
# previa y aparta los de hace más de 12 mensajes; ambos quedan guardados y el agente puede
# recuperarlos con `retrieve_context`. Resume lo antiguo al 70 % y protege de desbordes.
# El preset `stale_tool_cleanup` los aparta a los 5 mensajes (dos turnos): en proyectos con muchos
# archivos el agente olvidaba lo que acababa de leer y volvía a empezar.
def _saver_strategies() -> list:
    return [
        "large_tool_offloading",
        Offload.drop("tool_results").when(preserve_recent=12),
        "proactive_summarization",
        "overflow_protection",
    ]


def context_manager_option(config: FactorieConfig):
    if config.optimization.context_strategy == "saver":
        # Estrategias nuevas por agente: create_harness crea un ContextManager propio para cada uno.
        return {"strategies": _saver_strategies()}
    return "auto"


def _output_options(print_output: bool) -> dict:
    # Por defecto Strands imprime en la terminal todo lo que dice el agente; en el panel sobra.
    return {} if print_output else {"callback_handler": None}


def _plugins(todos: bool) -> list[str]:
    # "environment" da al agente el contexto del sistema; "todos" añade `todo_write`.
    return ["todos", "environment"] if todos else ["environment"]


LOCAL_NOTE = """

# Entorno de ejecución
- Trabajas en la máquina del usuario, con su red y su Docker. Puedes usar `docker compose up -d --build` para \
construir y levantar el proyecto: hazlo y comprueba `docker compose ps`, los logs y sus rutas HTTP.
- Si una imagen da `not found`, la etiqueta no existe: corrígela en el Compose. No es un problema de red.
- Hay otros proyectos del usuario en marcha. No pares, borres ni modifiques sus contenedores, volúmenes, bases \
de datos o archivos: actúa solo sobre el WORKDIR y el Compose de este proyecto.
- Antes de publicar un puerto mira cuáles están ocupados (`ss -ltn`). Si hay conflicto, cambia el de ESTE \
proyecto con su variable en `.env`.
- Nunca ejecutes pruebas ni migraciones contra una base de datos que no haya creado este proyecto: lo que \
escucha en localhost:5432 puede ser de otro. Usa la URL de la base de su Compose.
- Sin `sudo` ni instalaciones globales."""


def runtime_note(runtime: Runtime) -> str:
    """Lo que el agente debe saber del sitio donde se ejecutan sus comandos."""
    if not isinstance(runtime, DockerRuntime):
        return LOCAL_NOTE
    network = {
        "open": "Hay acceso a Internet.",
        "none": "No hay red: no puedes instalar dependencias ni descargar nada.",
        "controlled": (
            "Solo hay salida HTTPS a estos dominios: " + ", ".join(runtime.policy.allowed_domains) + ". "
            "El resto da error 403 o no resuelve: no insistas ni intentes rodearlo; si uno es imprescindible, "
            "di en tu respuesta cuál falta para que el usuario lo autorice."
        ),
    }[runtime.policy.network]
    return (
        "\n\n# Entorno de ejecución\n"
        "- Todo se ejecuta en un contenedor Linux propio del proyecto, con Python 3.12, uv, Node 24, npm, git y "
        "Chromium (`/usr/bin/chromium`, con `--no-sandbox`). No tienes root ni `apt`: instala dependencias con uv "
        "o npm.\n"
        f"- {network}\n"
        "- Hay PostgreSQL y Redis reales para probar, aunque no Docker. `factorie-postgres USUARIO BASE` arranca "
        "PostgreSQL en 127.0.0.1:5432 (sin contraseña) y crea ese usuario y esa base; Redis: "
        "`redis-server --daemonize yes --bind 127.0.0.1`. Úsalos para migraciones y pruebas de integración.\n"
        "- Solo persiste con seguridad lo que está en el WORKDIR.\n"
        "- Un `.venv` o `node_modules` creado fuera del contenedor puede no funcionar: recréalo."
    )


def create_orchestrator(
    session_manager, runtime: Runtime, storage=None, hooks=None, config=None, mode=None, single_todos=True,
    print_output=True,
):
    config = config or load_config()
    mode = mode or (config.team.mode if config.team.mode != "auto" else "single")
    # Se reenvían a los subagentes: el panel ve todo el flujo y las políticas les aplican igual.
    all_hooks = [*(hooks or []), PolicyHooks(config, runtime), RetryOnLoop(), ProgressGuard()]
    command_tools = [
        make_command_tool(spec, runtime, config.terminal) for spec in config.command_tools if spec.enabled
    ]
    mcp_clients = [build_mcp_client(server, runtime) for server in config.mcp_servers if server.enabled]

    if mode == "team" and any(s.enabled for s in config.team.specialists.values()):
        return _create_team(
            config, session_manager, runtime, storage, all_hooks, command_tools, mcp_clients, print_output
        )
    return _create_single(
        config, session_manager, runtime, storage, all_hooks, command_tools, mcp_clients, single_todos, print_output
    )


# --------------------------------------------------------------------------- agente único
def _create_single(
    config, session_manager, runtime, storage, hooks, command_tools, mcp_clients, todos=True, print_output=True
):
    flags = config.orchestrator.tools
    builtin_tools: dict = {
        "*": False,
        "shell": flags.shell,
        "read": flags.read,
        "write": flags.write,
        "edit": flags.edit,
        "web_fetch": flags.web_fetch,
        "subagent": {"max_depth": flags.subagent_max_depth} if flags.subagent else False,
    }

    tools: list = []
    if flags.handoff_to_user:
        tools.append(handoff_to_user)
    if flags.screenshot:
        tools.append(make_screenshot_tool(runtime))
    if flags.server_check:
        tools.append(make_server_check_tool(runtime))
    if config.verification.enabled:
        tools.append(make_verify_project_tool(runtime, config))
    tools += command_tools + mcp_clients

    return create_harness(
        name="factorie_agent",
        **_output_options(print_output),
        model=build_model(config.model),
        instructions=build_instructions(config, runtime.workdir) + runtime_note(runtime),
        builtin_tools=builtin_tools,
        builtin_plugins=_plugins(todos),
        tools=tools,
        session=session_manager,
        storage=storage,
        sandbox=runtime.sandbox,
        hooks=hooks,
        background_tasks=False,
        context_manager=context_manager_option(config),
        # Memoria/skills del harness apagadas: evitan llamadas extra al modelo gratuito
        # y no cargan skills de herramientas que no están instaladas.
        memory=False,
        skills=False,
    )


# ------------------------------------------------------------------------- modo equipo
def make_specialist_builder(
    config: FactorieConfig,
    runtime: Runtime,
    hooks: list,
    command_tools: list,
    mcp_clients: list,
    print_output: bool = True,
):
    """Construye un especialista nuevo para cada delegación (contexto limpio, sin historial)."""
    rules = _active_rules(config)
    enabled = [k for k, s in config.team.specialists.items() if s.enabled]

    def builder(spec: AgentSpec):
        key = spec.agent_type or enabled[0]
        specialist = config.team.specialists[key]
        granted = list(specialist.tools)

        tools: list = []
        if "handoff_to_user" in granted:
            tools.append(handoff_to_user)
        if "screenshot" in granted:
            tools.append(make_screenshot_tool(runtime))
        if "server_check" in granted:
            tools.append(make_server_check_tool(runtime))
        if config.verification.enabled and key in {"coding_agent", "testing_agent"}:
            tools.append(make_verify_project_tool(runtime, config))
        if "command_tools" in granted:
            tools += command_tools
        if "mcp" in granted:
            tools += mcp_clients

        model_config = config.model
        if specialist.model_id:
            model_config = config.model.model_copy(update={"model_id": specialist.model_id})

        return create_harness(
            name=key,
            **_output_options(print_output),
            model=build_model(model_config),
            instructions=build_specialist_prompt(
                key, specialist.instructions, granted, rules, str(runtime.workdir), config.optimization.prompt_style
            )
            + runtime_note(runtime),
            # Sin `subagent`: los especialistas no delegan.
            builtin_tools={"*": False, **{name: name in granted for name in _BUILTIN_FILE_TOOLS}},
            # Ya reciben una tarea acotada: la lista de tareas solo si se fuerza en Configuración.
            builtin_plugins=_plugins(config.optimization.todos == "always"),
            tools=tools,
            sandbox=runtime.sandbox,
            hooks=hooks,
            background_tasks=False,
            context_manager=context_manager_option(config),
            memory=False,
            skills=False,
        )

    return builder


def make_team_tool(config: FactorieConfig, builder) -> object:
    enabled = [k for k, s in config.team.specialists.items() if s.enabled]
    presets = {key: Preset(description=SPECIALIST_DESCRIPTIONS[key]) for key in enabled}
    return make_subagent(
        builder=builder,
        presets=presets,
        default_preset="coding_agent" if "coding_agent" in enabled else enabled[0],
        # El rol fija prompt y tools; el orquestador solo elige el agente, la tarea y el contexto.
        instructions=Fixed(None),
        tools=Fixed(None),
        mcp_servers=Fixed(None),
        model=Inherit(),
        context=Choice(["none", "no_tools"]),
        max_depth=1,
    )


def _create_team(
    config, session_manager, runtime, storage, hooks, command_tools, mcp_clients, print_output=True
):
    enabled = [k for k, s in config.team.specialists.items() if s.enabled]
    builder = make_specialist_builder(config, runtime, hooks, command_tools, mcp_clients, print_output)

    return create_harness(
        name="orquestador",
        **_output_options(print_output),
        model=build_model(config.model),
        instructions=build_team_orchestrator_prompt(
            config.team.instructions, enabled, _active_rules(config), str(runtime.workdir), config.optimization.prompt_style
        )
        + runtime_note(runtime),
        # El orquestador no escribe código ni ejecuta comandos: solo lee y delega.
        builtin_tools={"*": False, "read": True},
        # El orquestador sí lleva la lista: le sirve para seguir qué agente hace qué.
        builtin_plugins=_plugins(config.optimization.todos != "never"),
        tools=[make_team_tool(config, builder), handoff_to_user],
        session=session_manager,
        storage=storage,
        sandbox=runtime.sandbox,
        hooks=hooks,
        background_tasks=False,
        context_manager=context_manager_option(config),
        memory=False,
        skills=False,
    )
