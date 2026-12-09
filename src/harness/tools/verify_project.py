from strands import tool

from harness.config.agent_config import FactorieConfig
from harness.execution.machine import Machine
from harness.verification.verifier import verify


def make_verify_project_tool(machine: Machine, config: FactorieConfig):
    @tool
    def verify_project() -> str:
        """Comprueba el proyecto completo igual que lo hará el harness al terminar la tarea.

        Revisa Docker Compose y los Dockerfile, arranca los servicios de imagen del Compose (base de datos,
        Redis…) y, en una copia limpia (sin tu .venv ni node_modules), instala cada paquete, aplica las
        migraciones contra esa base, ejecuta todas las pruebas y arranca cada aplicación web llamando a sus
        rutas GET. Si todo pasa, construye y levanta el Compose completo, que queda en marcha. No modifica
        los archivos del proyecto. Puede tardar varios minutos: úsala cuando creas que has terminado, no
        después de cada cambio.
        """
        report = verify(machine, config)
        if not report.checks:
            return "No hay nada que comprobar automáticamente: verifica tú el resultado y di cómo lo hiciste."
        verdict = "FALLA: el trabajo NO está terminado." if report.failed else "CORRECTO."
        return f"{verdict}\n\n{report.for_agent()}"

    return verify_project
