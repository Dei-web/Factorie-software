from strands import tool

from harness.execution.machine import Machine


def make_screenshot_tool(machine: Machine):
    @tool
    def screenshot(target: str, width: int = 1280, height: int = 2000) -> dict:
        """Renderiza una página web en un navegador real y te devuelve la imagen para que la MIRES.

        Úsala para verificar cualquier interfaz web: después de crearla y después de cada cambio
        visual. Revisa críticamente la imagen: ¿se ve todo el contenido importante?, ¿la tipografía
        y el estilo son los pedidos?, ¿hay elementos rotos, solapados o vacíos?

        Args:
            target: Ruta a un .html del proyecto (relativa al proyecto) o una URL http(s)://.
            width: Ancho del viewport en px. Usa 390 para revisar la versión móvil.
            height: Alto capturado en px (la captura no hace scroll; aumenta si la página es larga).
        """
        height = max(300, min(height, 6000))
        width = max(320, min(width, 1920))

        image, log = machine.run_browser(
            [
                "--headless",
                "--disable-gpu",
                "--hide-scrollbars",
                "--no-first-run",
                "--enable-logging=stderr",
                "--v=0",
                f"--window-size={width},{height}",
                "--virtual-time-budget=4000",
            ],
            target,
        )
        if image is None:
            return {"status": "error", "content": [{"text": f"No se pudo capturar {target}:\n{log[-1500:]}"}]}

        console = [
            line.split("] ", 1)[-1]
            for line in log.splitlines()
            if "CONSOLE" in line or "Uncaught" in line
        ]
        report = f"Captura de {target} a {width}x{height}px."
        report += (
            "\nErrores/mensajes de consola:\n" + "\n".join(console[:20])
            if console
            else "\nSin mensajes de consola."
        )

        return {
            "status": "success",
            "content": [
                {"text": report},
                {"image": {"format": "png", "source": {"bytes": image}}},
            ],
        }

    return screenshot
