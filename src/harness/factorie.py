import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from strands.session import SnapshotSessionManager
from strands.storage import LocalFileStorage

from harness.agents.orchester import create_orchestrator
from harness.config.agent_config import TODOS_MIN_SCORE, load_config
from harness.config.settings import GENERATED_PROJECTS_DIR
from harness.execution.runtime import Runtime, check_backend, create_runtime
from harness.memory.database import database
from harness.memory.manager import MemoryManager
from harness.observability.store import FlowEventStore
from harness.observability.tracer import FlowTracer
from harness.policies.budget import TokenBudget
from harness.verification.gate import VerificationGate
from harness.routing import route_task, score_task

PROJECT_ROOT = Path(__file__).resolve().parents[2]

memory_manager = MemoryManager(database)

flow_store = FlowEventStore(database)

session_storage = LocalFileStorage(
    base_dir=str(PROJECT_ROOT / "data" / "strands_sessions")
)

_STOPWORDS = {
    "a", "al", "con", "crea", "creame", "de", "del", "el", "en", "haz", "la", "las", "lo",
    "los", "me", "para", "por", "que", "quiero", "sobre", "un", "una", "uno", "y",
}


def project_slug(description: str, max_words: int = 4) -> str:
    """Nombre de carpeta legible a partir de la tarea: 'web-inteligencia-artificial-a1b2'."""
    text = unicodedata.normalize("NFKD", description).encode("ascii", "ignore").decode().lower()
    words = [w for w in re.findall(r"[a-z0-9]+", text) if w not in _STOPWORDS]
    base = "-".join(words[:max_words]) or "proyecto"
    return f"{base}-{uuid4().hex[:4]}"


def safe_project_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-.")
    if not name:
        raise ValueError("Nombre de proyecto vacío o inválido.")
    return name


@dataclass
class Application:
    agent: Any
    workdir: Path
    runtime: Runtime
    execution: Any
    is_new: bool
    tracer: FlowTracer
    budget: TokenBudget
    gate: VerificationGate
    mode: str


def resolve_mode(execution, description: str, workdir: Path, config, tracer: FlowTracer) -> str:
    """Modo de la conversación. Fijado en la configuración, se usa tal cual; en «auto» se decide
    una sola vez (al empezar) y se guarda, para que los mensajes siguientes no cambien de modo."""
    configured = config.team.mode
    if configured != "auto":
        if execution.mode != configured:
            execution.mode, execution.mode_reason = configured, "fijado en la configuración"
            if execution.mode_score is None and description:
                execution.mode_score = score_task(description, workdir)[0]
            memory_manager.save_execution(execution)
            tracer.record_routing(configured, configured, "fijado en la configuración")
        return configured

    if execution.mode in ("single", "team"):
        return execution.mode

    decision = route_task(description, workdir, config)
    execution.mode, execution.mode_reason = decision.mode, decision.reason
    execution.mode_score = decision.score
    memory_manager.save_execution(execution)
    tracer.record_routing(
        decision.mode,
        "auto",
        decision.reason,
        {"score": decision.score, "signals": decision.signals, "used_llm": decision.used_llm},
    )
    return decision.mode


def use_single_todos(config, score: int | None) -> bool:
    """¿El agente único usa `todo_write`? En "auto", solo si la tarea es de varios pasos."""
    setting = config.optimization.todos
    if setting != "auto":
        return setting == "always"
    # Sin puntuación (conversaciones anteriores a esta opción) se mantiene como antes.
    return score is None or score >= TODOS_MIN_SCORE


def create_application(
    conversation_key: str,
    description: str = "",
    project_name: str | None = None,
    print_output: bool = True,
) -> Application:
    """Crea (o retoma) el agente de una conversación.

    - Conversación existente: retoma su ejecución, su sesión (historial) y su proyecto.
    - Conversación nueva: usa ``project_name`` si se fijó con /proyecto; si no, crea una
      carpeta nueva en ``generated_projects/`` nombrada a partir de la tarea.
    - Decide el modo (agente único o equipo) según la configuración o, en «auto», la tarea.
    """
    config = load_config()
    # Antes de crear nada: sin Docker no debe quedar una conversación a medias.
    check_backend(config.sandbox)
    execution = memory_manager.get_conversation(conversation_key)
    is_new = execution is None

    if is_new:
        name = safe_project_name(project_name) if project_name else project_slug(description)
        workdir = GENERATED_PROJECTS_DIR / name
        execution = memory_manager.start_conversation(
            conversation_key=conversation_key,
            project_name=name,
            workdir=str(workdir),
        )

    workdir = Path(execution.workdir)
    # Se decide antes de crear la carpeta: un proyecto nuevo aún está vacío.
    tracer = FlowTracer(execution.execution_id, flow_store)
    mode = resolve_mode(execution, description, workdir, config, tracer)
    workdir.mkdir(parents=True, exist_ok=True)
    runtime = create_runtime(workdir, config.sandbox)

    session_manager = SnapshotSessionManager(
        session_id=execution.execution_id,
        storage=session_storage,
        save_latest_on="message",
    )

    budget = TokenBudget(config.optimization.token_budget, on_exceeded=tracer.record_budget)

    agent = create_orchestrator(
        session_manager=session_manager,
        runtime=runtime,
        storage=session_storage,
        hooks=[tracer, budget],
        config=config,
        mode=mode,
        print_output=print_output,
        single_todos=use_single_todos(config, execution.mode_score),
    )

    gate = VerificationGate(config, runtime, tracer, budget)

    return Application(agent, workdir, runtime, execution, is_new, tracer, budget, gate, mode)
