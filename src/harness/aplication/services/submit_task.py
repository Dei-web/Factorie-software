from strands.vended_tools.handoff_to_user import HANDOFF_INTERRUPT_NAME

from harness.config.agent_config import config_version
from harness.domain.state import PendingInterrupt, TaskResult
from harness.factorie import create_application, memory_manager, safe_project_name
from harness.policies.hooks import APPROVAL_INTERRUPT


class SubmitTask:
    """Envía tareas al agente manteniendo una conversación continua por ``conversation_key``.

    Cada clave (p. ej. ``"cli"`` o ``"telegram:<chat_id>"``) conserva su historial entre
    mensajes y entre reinicios del proceso, hasta que se llama a :meth:`reset`.
    """

    def __init__(self, print_output: bool = True):
        # Si el agente escribe en la terminal lo que va diciendo (útil solo en la CLI).
        self.print_output = print_output
        # conversation_key -> proyecto fijado con /proyecto para la próxima conversación.
        self.pinned_projects = {}
        # conversation_key -> {"agent", "execution", ...} (caché en proceso).
        self.conversations = {}
        # execution_id -> conversation_key, para ejecuciones esperando respuesta del usuario.
        self.pending_executions = {}

    def _get_conversation(self, conversation_key: str, description: str = ""):
        conversation = self.conversations.get(conversation_key)

        # Si la configuración cambió (modelo, prompt, tools…), se reconstruye el agente.
        # El historial no se pierde: la sesión se restaura desde disco. Con un interrupt
        # pendiente no se toca, porque su estado vive en el agente en memoria.
        if (
            conversation is not None
            and conversation["config_version"] != config_version()
            and conversation["execution"].execution_id not in self.pending_executions
        ):
            self.conversations.pop(conversation_key, None)
            conversation = None

        # Si el contenedor se paró o recreó (p. ej. desde el panel), sus servidores MCP murieron:
        # se reconstruye el agente para volver a conectarlos.
        if (
            conversation is not None
            and conversation["runtime"].ensure()
            and conversation["execution"].execution_id not in self.pending_executions
        ):
            self.conversations.pop(conversation_key, None)
            conversation = None

        if conversation is None:
            version = config_version()
            app = create_application(
                conversation_key=conversation_key,
                description=description,
                project_name=self.pinned_projects.pop(conversation_key, None),
                print_output=self.print_output,
            )
            conversation = {
                "agent": app.agent,
                "workdir": app.workdir,
                "runtime": app.runtime,
                "execution": app.execution,
                "is_new": app.is_new,
                "tracer": app.tracer,
                "budget": app.budget,
                "gate": app.gate,
                "mode": app.mode,
                "config_version": version,
            }
            self.conversations[conversation_key] = conversation

        return conversation

    def submit(self, description: str, conversation_key: str = "cli") -> TaskResult:
        conversation = self._get_conversation(conversation_key, description)
        agent = conversation["agent"]
        execution = conversation["execution"]

        # El contexto del proyecto solo hace falta al inicio; los mensajes siguientes
        # llegan tal cual, como en una conversación normal.
        if conversation["is_new"] and not agent.messages:
            prompt = (
                f"EXECUTION_ID: {execution.execution_id}\n"
                f"WORKDIR: {conversation['workdir']}\n\n"
                f"TAREA:\n{description}"
            )
        else:
            prompt = description
        conversation["is_new"] = False

        # El presupuesto de tokens es por petición: una respuesta a un interrupt (resume) sigue
        # contando contra la misma petición.
        conversation["budget"].reset()
        prompt += conversation["gate"].start()
        result = self._run(conversation, prompt)
        return self._process_result(result, conversation_key)

    @staticmethod
    def _run(conversation, prompt):
        try:
            # Otro proceso (u otra conversación del mismo proyecto) pudo parar el contenedor.
            conversation["runtime"].ensure()
            return conversation["agent"](prompt)
        except Exception as error:
            conversation["tracer"].record_failure(error)
            raise

    def resume(
        self,
        execution_id: str,
        interrupt_id: str | None = None,
        response=None,
        responses: dict | None = None,
    ) -> TaskResult:
        """Reanuda tras un interrupt. ``responses`` = {interrupt_id: respuesta} para varios a la vez."""
        conversation_key = self.pending_executions.get(execution_id)

        if conversation_key is None or conversation_key not in self.conversations:
            raise ValueError("No existe una ejecución pendiente.")

        answers = dict(responses or {})
        if interrupt_id is not None:
            answers[interrupt_id] = response

        conversation = self.conversations[conversation_key]
        result = self._run(
            conversation,
            [{"interruptResponse": {"interruptId": iid, "response": value}} for iid, value in answers.items()],
        )

        return self._process_result(result, conversation_key)

    def cancel(self, conversation_key: str = "cli") -> bool:
        """Detiene la tarea en curso de la conversación (en el siguiente punto seguro)."""
        conversation = self.conversations.get(conversation_key)
        if conversation is None:
            return False
        gate = conversation["gate"]
        gate.stop()
        if not gate.active:
            conversation["agent"].cancel(message="Tarea detenida por el usuario.")
        return True

    def reset(self, conversation_key: str = "cli") -> None:
        """Olvida la conversación: el próximo mensaje empieza una sesión nueva."""
        conversation = self.conversations.pop(conversation_key, None)

        if conversation is not None:
            self.pending_executions.pop(conversation["execution"].execution_id, None)
            workdir = conversation["workdir"]
            if not any(c["workdir"] == workdir for c in self.conversations.values()):
                conversation["runtime"].stop()

        memory_manager.reset_conversation(conversation_key)

    def select_project(self, project_name: str, conversation_key: str = "cli") -> str:
        """Reinicia la conversación y fija el proyecto en el que trabajará la siguiente."""
        name = safe_project_name(project_name)
        self.reset(conversation_key)
        self.pinned_projects[conversation_key] = name
        return name

    def current_project(self, conversation_key: str = "cli") -> str | None:
        conversation = self.conversations.get(conversation_key)
        if conversation is not None:
            return conversation["execution"].project_name
        execution = memory_manager.get_conversation(conversation_key)
        return None if execution is None else execution.project_name

    @staticmethod
    def _to_pending(interrupt) -> PendingInterrupt | None:
        if interrupt.name == HANDOFF_INTERRUPT_NAME:
            return PendingInterrupt(id=interrupt.id, kind="question", message=str(interrupt.reason))
        if interrupt.name.startswith(APPROVAL_INTERRUPT):
            reason = interrupt.reason if isinstance(interrupt.reason, dict) else {"message": str(interrupt.reason)}
            return PendingInterrupt(
                id=interrupt.id,
                kind="approval",
                message=str(reason.get("message", "El agente pide aprobación")),
                details=reason,
            )
        return PendingInterrupt(id=interrupt.id, kind="question", message=str(interrupt.reason))

    def _process_result(self, result, conversation_key: str) -> TaskResult:
        conversation = self.conversations[conversation_key]
        execution = conversation["execution"]

        # «Terminado» lo decide la verificación del harness, no el agente.
        result, response, cancelled = conversation["gate"].finish(
            result, lambda message: self._run(conversation, message)
        )

        pending = [
            p for p in (self._to_pending(i) for i in (result.interrupts or [])) if p is not None
        ]

        if result.stop_reason == "interrupt" and pending:
            self.pending_executions[execution.execution_id] = conversation_key
            first = pending[0]
            return TaskResult(
                execution_id=execution.execution_id,
                response=first.message,
                interrupted=True,
                interrupt_id=first.id,
                interrupts=pending,
            )

        self.pending_executions.pop(execution.execution_id, None)

        return TaskResult(
            execution_id=execution.execution_id,
            response=response,
            cancelled=cancelled,
        )
