from strands import tool

from harness.config.agent_config import FactorieConfig
from harness.execution.runtime import Runtime
from harness.verification.verifier import Verifier


def make_verify_project_tool(runtime: Runtime, config: FactorieConfig):
    @tool
    def verify_project() -> str:
        """Comprueba el proyecto completo igual que lo hará el harness al terminar la tarea.

        En una copia limpia (sin tu .venv ni node_modules) instala cada paquete, aplica las migraciones,
        ejecuta todas las pruebas, arranca cada aplicación web y llama a sus rutas GET, y revisa Docker
        Compose y los Dockerfile. No modifica el proyecto. Puede tardar varios minutos: úsala cuando
        creas que has terminado, no después de cada cambio.
        """
        report = Verifier(
            runtime,
            terminal=config.terminal,
            registry=runtime.mode == "docker" and config.sandbox.network != "none",
        ).run()
        if not report.checks:
            return "No hay nada que comprobar automáticamente: verifica tú el resultado y di cómo lo hiciste."
        verdict = "FALLA: el trabajo NO está terminado." if report.failed else "CORRECTO."
        return f"{verdict}\n\n{report.for_agent()}"

    return verify_project
