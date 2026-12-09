"""Prompts del modo equipo: los prompts de cada rol (prompt_*.py) más un apéndice con el
entorno real de Factorie-IA (carpeta del proyecto, tools disponibles y cómo delegar).

El apéndice se añade siempre, también a los prompts personalizados desde el panel, para que
el agente sepa con qué herramientas cuenta de verdad.
"""

from harness.prompts.compact import COMPACT_ORCHESTRATOR, COMPACT_SPECIALIST_PROMPTS
from harness.prompts.promp_coding import CODING_SYSTEM_PROMPT
from harness.prompts.prompt_orchester import ORCHESTER_SYSTEM_PROMPT
from harness.prompts.prompt_spec_writer import SPEC_WRITER_SYSTEM_PROMPT
from harness.prompts.prompt_testing import TESTING_SYSTEM_PROMPT
from harness.prompts.prompt_ux_ui import UX_UI_SYSTEM_PROMPT

# El orquestador original incluye reglas de una memoria persistente que este harness no tiene;
# el estado se lleva con todo_write y los artefactos en disco.
DEFAULT_TEAM_ORCHESTRATOR = ORCHESTER_SYSTEM_PROMPT.split("## PERSISTENT MEMORY RULES")[0].rstrip() + "\n"

DEFAULT_SPECIALIST_PROMPTS = {
    "spec_writer": SPEC_WRITER_SYSTEM_PROMPT,
    "ux_ui_agent": UX_UI_SYSTEM_PROMPT,
    "coding_agent": CODING_SYSTEM_PROMPT,
    "testing_agent": TESTING_SYSTEM_PROMPT,
}

SPECIALIST_LABELS = {
    "spec_writer": "Spec Writer",
    "ux_ui_agent": "UX/UI",
    "coding_agent": "Coding",
    "testing_agent": "Testing",
}

# Lo que ve el orquestador en el enum `agent_type` de la tool `subagent`.
SPECIALIST_DESCRIPTIONS = {
    "spec_writer": "Spec Writer: requisitos, arquitectura, contratos y plan de tareas (escribe spec/). Puede preguntar al usuario.",
    "ux_ui_agent": "UX/UI: flujos, estructura de pantallas, componentes, estilo visual y estados de la interfaz.",
    "coding_agent": "Coding: implementa en el código del proyecto y verifica que compila y arranca.",
    "testing_agent": "Testing: verificación independiente (tests, servidores, capturas); devuelve PASS/FAIL/BLOCKED/PARTIAL con defectos.",
}

TOOL_HELP = {
    "shell": "`shell`: ejecutar comandos en la carpeta del proyecto (sujeto a la política de terminal)",
    "read": "`read`: leer archivos; sobre una carpeta devuelve su árbol de archivos",
    "write": "`write`: crear o sobrescribir archivos",
    "edit": "`edit`: reemplazar texto exacto en un archivo",
    "web_fetch": "`web_fetch`: leer páginas web",
    "screenshot": "`screenshot`: capturar una página web o HTML del proyecto para revisarla",
    "server_check": "`server_check`: arrancar un servidor, comprobar que responde y apagarlo (nunca uses `&` en shell)",
    "handoff_to_user": "`handoff_to_user`: hacerle una pregunta al usuario y esperar su respuesta",
    "command_tools": "tools de comando definidas por el usuario",
    "mcp": "tools de los servidores MCP configurados",
}


def _rules_block(rules: list[str]) -> str:
    if not rules:
        return ""
    return "\n\n# Reglas del usuario (obligatorias)\n" + "\n".join(f"- {r}" for r in rules)


def orchestrator_appendix(enabled: list[str], workdir: str) -> str:
    agents = "\n".join(f"- `{key}` — {SPECIALIST_DESCRIPTIONS[key]}" for key in enabled)
    return f"""

## RUNTIME — CÓMO FUNCIONA ESTE EQUIPO EN FACTORIE-IA

Carpeta del proyecto (WORKDIR): `{workdir}`

Especialistas disponibles ahora mismo (solo estos; si falta uno, no lo inventes):
{agents}

- Delegas con la tool `subagent`, indicando `agent_type` (uno de los de arriba) y `task`. El
  `task` es TODO lo que el especialista sabrá: objetivo, contexto, entradas (rutas de archivos
  como `spec/...`), alcance, restricciones, criterios de aceptación y el informe que debe devolver.
- Cada delegación espera a que el especialista termine y te devuelve su informe final.
- Con `context: "no_tools"` el especialista ve además los mensajes de texto de esta conversación
  (útil para pasarle lo que dijo el usuario). Por defecto empieza de cero.
- Todos trabajan sobre la misma carpeta del proyecto: los artefactos se pasan por archivos.
  La especificación vive en `spec/`; pide a cada agente que deje sus entregables en disco.
- Tú NO tienes `shell`, `write` ni `edit`: no puedes modificar NINGÚN archivo, tampoco los de `spec/`,
  ni ejecutar comandos. Si hay que cambiar la especificación (p. ej. con decisiones del usuario),
  delégalo enseguida con `subagent` en `spec_writer` (o en otro disponible) pasándole las decisiones;
  no releas antes todos los archivos ni anuncies ediciones que no puedes hacer. Usa
  `read` (con rutas absolutas dentro del WORKDIR) para revisar los entregables y validar cada handoff;
  `read` sobre una carpeta (p. ej. el WORKDIR) te devuelve su árbol de archivos. Si el proyecto
  está vacío, no insistas: es nuevo y hay que empezar delegando.
- Lleva el estado del trabajo con `todo_write` (tareas, agente asignado, estado).
- Divide los proyectos grandes: una delegación por servicio o módulo, nunca «impleméntalo todo».
- Si un especialista termina a medias o falla, no reenvíes la tarea original: lo hecho sigue en disco.
  Delega solo lo que falta, con los archivos y errores concretos, y di qué NO hay que rehacer.
- Lanza varios especialistas en paralelo solo si no tocan los mismos archivos.
- Si necesitas una respuesta del usuario (tuya o de un especialista), llama a `handoff_to_user` con
  todas las preguntas en `message`. NUNCA las escribas en tu respuesta final: eso termina la tarea
  en vez de pausarla. Lo que no sea imprescindible, decídelo tú con un valor razonable y sigue.
- Antes de terminar una tarea con código, `testing_agent` debe haber pasado `verify_project`. El harness
  repite esa verificación por su cuenta y te devuelve los fallos: un «listo» sin comprobar no sirve.
- No culpes al entorno sin una prueba. Di siempre qué se ejecutó de verdad y qué queda sin verificar.
- Responde al usuario en su idioma (normalmente español), breve y con el estado real.
"""


# Para cualquiera que tenga `edit`: evita los «old_str did not appear verbatim».
EDIT_RULES = """
- En `edit`, `old_str` es texto copiado exacto de una lectura reciente del archivo, SIN los
  números de línea que añade `read`. Nunca lo escribas de memoria ni supongas que otro archivo dice
  lo mismo; si no lo tienes fresco, lee solo el fragmento (offset/limit). Usa el trozo más corto que
  sea único y no repitas una edición que ya se aplicó."""

# Disciplina de trabajo para quien escribe y prueba código: menos llamadas desperdiciadas.
EFFICIENCY_RULES = """
- Lee solo los archivos que vas a cambiar o necesitas. No hagas rondas de revisión leyendo el proyecto
  entero: para comprobar el código, ejecuta pruebas, imports o un linter y corrige lo que falle.
- Si un resultado es incorrecto (NaN, valores absurdos, salida vacía), localiza la causa antes de
  tocar nada: revisa la lógica implicada o añade un diagnóstico. No cambies parámetros al azar.
- Nunca captures un error para que una comprobación pase (`except Exception: pass`, `|| true`, saltarse
  pruebas): si una migración o un arranque falla, debe fallar a la vista. Aunque te lo pidan así,
  arregla la causa o informa de que sigue roto.
- Cuando tu tarea funcione y esté verificada, termina. Nada de retoques que no se pidieron
  (eliminar warnings inofensivos, renombrar, reordenar)."""


TESTING_RULES = """
- Empieza EJECUTANDO las pruebas que ya existen, no leyendo el código: es lo primero tras localizar cómo
  se lanzan. Si hay varios servicios, una ejecución por servicio para que un fallo no oculte los demás.
- Lee solo los archivos que aparezcan en los errores. Un error de import o de colección ya es un
  defecto: anótalo con su traza y sigue con el siguiente; no leas el resto del proyecto buscando más.
- Entrega el informe en cuanto tengas los resultados, aunque todo falle."""


def specialist_appendix(key: str, tools: list[str], workdir: str) -> str:
    available = "\n".join(f"- {TOOL_HELP[t]}" for t in tools if t in TOOL_HELP)
    can_ask = "handoff_to_user" in tools
    return f"""

## RUNTIME — TU ENTORNO EN FACTORIE-IA

- Eres `{key}` dentro del equipo; te invoca el orquestador con una tarea concreta.
- Carpeta del proyecto (WORKDIR): `{workdir}`. Todo tu trabajo va ahí dentro.
- `read`, `write` y `edit` exigen rutas ABSOLUTAS: `{workdir}/<ruta>`. `shell` ya se ejecuta
  en esa carpeta, así que ahí puedes usar rutas relativas.
- Tools disponibles:
{available}
- {"Si te falta una decisión que solo puede tomar el usuario, pregúntale con `handoff_to_user`." if can_ask else "No puedes hacer preguntas: si falta información, asume lo razonable, dilo en el informe y sigue."}
- No hagas commit, push ni deploy salvo que la tarea lo pida explícitamente.{EDIT_RULES if "edit" in tools else ""}{EFFICIENCY_RULES if key in ("coding_agent", "testing_agent") else ""}{TESTING_RULES if key == "testing_agent" else ""}
- Tu ÚLTIMO mensaje es lo único que vuelve al orquestador: pon ahí el informe completo
  (qué hiciste, archivos, verificación real con comandos y resultados, problemas abiertos).
- Escribe el informe en el idioma de la tarea.
"""


def default_orchestrator_prompt(style: str = "compact") -> str:
    return COMPACT_ORCHESTRATOR if style == "compact" else DEFAULT_TEAM_ORCHESTRATOR


def default_specialist_prompt(key: str, style: str = "compact") -> str:
    return (COMPACT_SPECIALIST_PROMPTS if style == "compact" else DEFAULT_SPECIALIST_PROMPTS)[key]


def build_team_orchestrator_prompt(
    custom: str | None, enabled: list[str], rules: list[str], workdir: str, style: str = "compact"
) -> str:
    base = custom or default_orchestrator_prompt(style)
    return base + orchestrator_appendix(enabled, workdir) + _rules_block(rules)


def build_specialist_prompt(
    key: str, custom: str | None, tools: list[str], rules: list[str], workdir: str, style: str = "compact"
) -> str:
    base = custom or default_specialist_prompt(key, style)
    return base + specialist_appendix(key, tools, workdir) + _rules_block(rules)
