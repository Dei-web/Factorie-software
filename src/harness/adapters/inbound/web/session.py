"""Conversaciones lanzadas desde el panel web: una tarea a la vez por conversación,
en un hilo aparte, con soporte para preguntas, aprobaciones y detener la tarea."""

import threading
import traceback

from harness.config.agent_config import ShellRule, load_config, save_config
from harness.memory.manager import MemoryManager


class WebSession:
    def __init__(self, memory: MemoryManager):
        self.memory = memory
        self._service = None
        self._lock = threading.Lock()
        self.state: dict[str, dict] = {}

    def _get_service(self):
        if self._service is None:
            from harness.aplication.services.submit_task import SubmitTask

            self._service = SubmitTask(print_output=False)
        return self._service

    # ---------------------------------------------------------------- estado
    def status(self, key: str) -> dict:
        state = self.state.get(key, {})
        project = None
        if self._service is not None:
            try:
                project = self._service.current_project(key)
            except Exception:
                project = None
        if project is None:
            execution = self.memory.get_conversation(key)
            project = execution.project_name if execution else None
        pinned = self._service.pinned_projects.get(key) if self._service else None
        execution = self.memory.get_conversation(key)
        return {
            "conversation_key": key,
            "busy": state.get("busy", False),
            "stopping": state.get("stopping", False),
            "execution_id": state.get("execution_id") or (execution.execution_id if execution else None),
            "project": pinned or project,
            "pending": [p for p in state.get("pending") or [] if "answer" not in p],
            "last_response": state.get("last_response"),
            "last_error": state.get("last_error"),
        }

    # ------------------------------------------------------------- ejecución
    def _start(self, key: str, job) -> None:
        with self._lock:
            state = self.state.setdefault(key, {})
            if state.get("busy"):
                raise RuntimeError("El agente ya está trabajando en esta conversación.")
            state.update(busy=True, stopping=False, last_error=None)

        def run():
            try:
                result = job(self._get_service())
                state.update(
                    execution_id=result.execution_id,
                    last_response=None if result.interrupted else result.response,
                    pending=[p.model_dump() for p in result.interrupts] if result.interrupted else None,
                )
            except Exception as error:
                state["last_error"] = f"{type(error).__name__}: {error}"
                traceback.print_exc()
            finally:
                state["busy"] = False
                state["stopping"] = False

        threading.Thread(target=run, daemon=True, name=f"factorie-{key}").start()

    def send(self, key: str, text: str) -> None:
        if self.state.get(key, {}).get("pending"):
            raise RuntimeError("El agente espera tu respuesta o aprobación antes de seguir.")
        self._start(key, lambda service: service.submit(text, key))

    def reply(self, key: str, interrupt_id: str | None, text: str | None = None,
              approved: bool | None = None, always: bool = False) -> None:
        """Responde a un interrupt. Cuando todos los pendientes tienen respuesta, el agente sigue."""
        state = self.state.get(key, {})
        pending = state.get("pending") or []
        open_items = [p for p in pending if "answer" not in p]
        if not open_items:
            raise RuntimeError("No hay nada pendiente.")
        item = next((p for p in open_items if p["id"] == interrupt_id), open_items[0])

        if item["kind"] == "approval":
            if approved is None:
                raise RuntimeError("Indica si apruebas o rechazas.")
            item["answer"] = {"approved": bool(approved)}
            command = item.get("details", {}).get("command")
            if approved and always and command:
                self._allow_always(command)
        else:
            if not (text or "").strip():
                raise RuntimeError("Escribe una respuesta.")
            item["answer"] = text.strip()

        if any("answer" not in p for p in pending):
            return  # aún faltan respuestas

        responses = {p["id"]: p["answer"] for p in pending}
        execution_id = state["execution_id"]

        def job(service):
            state["pending"] = None
            return service.resume(execution_id, responses=responses)

        self._start(key, job)

    @staticmethod
    def _allow_always(command: str) -> None:
        config = load_config()
        pattern = " ".join(command.split())
        if not any(r.pattern == pattern for r in config.terminal.rules):
            config.terminal.rules.insert(0, ShellRule(pattern=pattern, action="allow", note="Aprobado siempre desde el panel"))
            save_config(config)

    def stop(self, key: str) -> None:
        state = self.state.get(key, {})
        if not state.get("busy"):
            raise RuntimeError("No hay ninguna tarea en curso.")
        state["stopping"] = True
        self._get_service().cancel(key)

    def reset(self, key: str) -> None:
        if self.state.get(key, {}).get("busy"):
            raise RuntimeError("Espera a que el agente termine o detenlo.")
        self._get_service().reset(key)
        self.state.pop(key, None)

    def select_project(self, key: str, name: str) -> str:
        if self.state.get(key, {}).get("busy"):
            raise RuntimeError("Espera a que el agente termine o detenlo.")
        name = self._get_service().select_project(name, key)
        self.state.pop(key, None)
        return name
