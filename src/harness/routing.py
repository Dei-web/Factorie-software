"""Modo «auto»: ¿esta tarea merece el equipo de especialistas o basta un agente?

1. Clasificador por reglas (gratis, sin llamar al modelo): puntúa la tarea según su tamaño, si el
   proyecto es nuevo, cuántos dominios toca (frontend, backend, datos, auth…) y si es un cambio
   puntual. Puntuación alta → equipo; baja → agente único.
2. Solo en la franja dudosa, y si está activado, una llamada mínima al modelo (~300 tokens de
   entrada, 1 palabra de salida) desempata. Si falla, se elige agente único (lo más barato).
"""

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from harness.config.agent_config import FactorieConfig

_IGNORED = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", ".next", "target"}

# Construir algo nuevo y con entidad propia.
_BUILD = re.compile(
    r"\b(crea|crear|creame|construye|construir|desarrolla|desarrollar|haz(me)?|hacer|implementa|"
    r"genera|disena|monta|build|create|develop|make)\b"
)
_PRODUCT = re.compile(
    r"\b(aplicacion|app|sistema|plataforma|sitio|web|pagina|api|backend|servicio|juego|dashboard|"
    r"panel|tienda|ecommerce|saas|crm|erp|bot|cli|herramienta|landing|portal|blog|application|"
    r"platform|website|game|store)\b"
)
# Dominios distintos que suele haber que coordinar.
_DOMAINS = {
    "frontend": r"\b(frontend|front|interfaz|ui|ux|react|vue|angular|svelte|html|css|tailwind|pantalla|vista|diseno)\b",
    "backend": r"\b(backend|api|rest|graphql|endpoint|servidor|server|fastapi|django|flask|express|gin|spring)\b",
    "datos": r"\b(base de datos|bd|database|db|sql|postgres(ql)?|mysql|sqlite|mongo(db)?|redis|orm|migracion|modelo de datos)\b",
    "auth": r"\b(auth|autenticacion|login|registro|usuarios|roles|permisos|jwt|oauth|sesion)\b",
    "pagos": r"\b(pago|pagos|stripe|paypal|checkout|factura)\b",
    "tiempo real": r"\b(websocket|tiempo real|realtime|chat|notificaciones|push)\b",
    "infra": r"\b(docker|kubernetes|deploy|despliegue|ci|cd|nginx|aws|cloud)\b",
    "tests": r"\b(tests?|pruebas|testing|cobertura|e2e)\b",
    "integraciones": r"\b(integracion|integra|webhook|api externa|scraping|correo|email|sms)\b",
}
# Cambios puntuales sobre algo que ya existe.
_SMALL = re.compile(
    r"\b(arregla|corrige|fix|bug|error|falla|fallo|cambia|renombra|ajusta|mueve|elimina|borra|quita|"
    r"actualiza|typo|por que|porque no|ya funciona|revisa|explica|que hace|mejora el texto|color|"
    r"boton|margen|estilo de)\b"
)


@dataclass
class RouteDecision:
    mode: str  # "single" | "team"
    score: int
    reason: str
    signals: list[str] = field(default_factory=list)
    used_llm: bool = False


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return text.lower()


def _project_files(workdir: Path, limit: int = 400) -> int:
    count = 0
    if not workdir.exists():
        return 0
    for path in workdir.rglob("*"):
        if any(part in _IGNORED for part in path.relative_to(workdir).parts):
            continue
        if path.is_file():
            count += 1
            if count >= limit:
                break
    return count


def score_task(description: str, workdir: Path) -> tuple[int, list[str]]:
    text = _normalize(description)
    score = 0
    signals: list[str] = []

    files = _project_files(workdir)
    if files == 0:
        score += 1
        signals.append("proyecto nuevo (+1)")
    elif files > 40:
        signals.append(f"proyecto existente con {files}+ archivos")

    words = len(text.split())
    if words > 120:
        score += 3
        signals.append(f"tarea larga, {words} palabras (+3)")
    elif words > 50:
        score += 2
        signals.append(f"tarea detallada, {words} palabras (+2)")
    elif words > 20:
        score += 1
        signals.append(f"{words} palabras (+1)")

    if _BUILD.search(text) and _PRODUCT.search(text):
        score += 2
        signals.append("construir un producto nuevo (+2)")

    domains = [name for name, pattern in _DOMAINS.items() if re.search(pattern, text)]
    if len(domains) >= 2:
        bonus = min(len(domains) - 1, 4)
        score += bonus
        signals.append(f"{len(domains)} dominios: {', '.join(domains)} (+{bonus})")
    elif domains:
        signals.append(f"un dominio: {domains[0]}")

    items = len(re.findall(r"(^|\n)\s*([-*•]|\d+[.)])\s+", description))
    if items >= 3:
        score += 2
        signals.append(f"{items} requisitos enumerados (+2)")

    if _SMALL.search(text) and files > 0:
        score -= 3
        signals.append("cambio puntual sobre código existente (−3)")
    elif _SMALL.search(text):
        score -= 1
        signals.append("parece un cambio puntual (−1)")

    if words <= 8 and "?" in description:
        score -= 2
        signals.append("pregunta corta (−2)")

    return score, signals


_ROUTER_PROMPT = """Decide si una tarea de desarrollo necesita un EQUIPO de agentes especialistas \
(especificación, diseño, código y testing separados) o la puede hacer UN solo agente.
EQUIPO solo si es un producto nuevo de tamaño medio o grande, con varias piezas que coordinar \
(p. ej. frontend + backend + base de datos + auth) o requisitos extensos.
UNICO para cambios, arreglos, scripts, componentes sueltos, prototipos o apps pequeñas.
Responde solo con una palabra: EQUIPO o UNICO."""


def _ask_model(description: str, config: FactorieConfig) -> str | None:
    from strands import Agent

    from harness.config.models import build_model

    try:
        model_config = config.model.model_copy(update={"max_tokens": 8, "temperature": 0.0})
        agent = Agent(model=build_model(model_config), system_prompt=_ROUTER_PROMPT, callback_handler=None)
        answer = _normalize(str(agent(f"Tarea:\n{description[:2000]}")))
    except Exception:
        return None
    if "equipo" in answer:
        return "team"
    if "unico" in answer:
        return "single"
    return None


def route_task(description: str, workdir: Path, config: FactorieConfig) -> RouteDecision:
    routing = config.team.routing
    score, signals = score_task(description, workdir)

    if score >= routing.team_threshold:
        return RouteDecision("team", score, f"puntuación {score} ≥ {routing.team_threshold}", signals)
    if score <= routing.single_threshold:
        return RouteDecision("single", score, f"puntuación {score} ≤ {routing.single_threshold}", signals)

    if routing.llm_for_doubtful:
        mode = _ask_model(description, config)
        if mode:
            label = "equipo" if mode == "team" else "agente único"
            return RouteDecision(mode, score, f"caso dudoso (puntuación {score}): el modelo eligió {label}", signals, True)
    return RouteDecision("single", score, f"caso dudoso (puntuación {score}): agente único por ser más barato", signals)
