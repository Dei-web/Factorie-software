import tempfile
import time

from strands import tool

from harness.execution.runtime import Runtime


def make_server_check_tool(runtime: Runtime):
    @tool
    def server_check(command: str, port: int, paths: list[str] | None = None, startup_timeout: int = 30) -> str:
        """Arranca un servidor, espera a que responda, hace peticiones GET y SIEMPRE lo detiene.

        Es la ÚNICA forma correcta de verificar que un servidor (uvicorn, flask, npm run dev,
        http.server...) levanta y responde. Nunca lances servidores con `&` desde `shell`:
        quedan colgados y bloquean la herramienta.

        Args:
            command: Comando que arranca el servidor en primer plano, p. ej.
                "uv run uvicorn src.main:app --port 8010". Se ejecuta en el directorio del proyecto.
            port: Puerto en el que escucha (en 127.0.0.1). Elige uno poco común (8010-8099).
            paths: Rutas a pedir con GET una vez arrancado, p. ej. ["/", "/docs", "/usuarios"].
            startup_timeout: Segundos máximos esperando a que el puerto responda.
        """
        paths = paths or ["/"]
        startup_timeout = max(3, min(startup_timeout, 120))
        base = f"http://127.0.0.1:{port}"

        status, _ = runtime.fetch(base + "/", timeout=1)
        if status is not None:
            return f"El puerto {port} ya está en uso por otro proceso. Usa otro puerto."

        with tempfile.TemporaryFile() as log:
            proc = runtime.start_server(command, log)
            lines: list[str] = []
            try:
                ready = False
                deadline = time.monotonic() + startup_timeout
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        break
                    code, _ = runtime.fetch(base + "/", timeout=1)
                    if code is not None:
                        ready = True
                        break
                    time.sleep(0.5)

                if ready:
                    lines.append(f"Servidor arriba en {base}.")
                    for path in paths:
                        code, body = runtime.fetch(base + (path if path.startswith("/") else "/" + path))
                        lines.append(f"\nGET {path} -> {code}\n{body}")
                elif proc.poll() is not None:
                    lines.append(f"El servidor terminó antes de responder (código {proc.returncode}).")
                else:
                    lines.append(f"El servidor no respondió en {startup_timeout}s.")
            finally:
                proc.stop()

            log.seek(0)
            output = log.read().decode("utf-8", "replace")[-3000:]

        lines.append("\nServidor detenido.\n--- log del servidor (final) ---\n" + output)
        return "\n".join(lines)

    return server_check
