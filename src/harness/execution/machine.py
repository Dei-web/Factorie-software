"""La máquina donde vive y se ejecuta un proyecto.

El agente trabaja en ella como un desarrollador: ejecuta comandos, lee y escribe archivos y maneja Docker,
con acceso completo. No hay contenedor ni proxy de por medio; el control lo ponen las reglas de la terminal
(permitir, preguntar, denegar) y las aprobaciones del panel.

Hoy solo existe ``LocalMachine``: el equipo donde corre el harness. Para trabajar en otra máquina (por
ejemplo un servidor en casa) basta con implementar el protocolo ``Machine`` con su transporte (SSH o un
pequeño servicio) y darla de alta en ``MachineConfig``; el resto del harness no cambia.
"""

import glob
import os
import shutil
import signal
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import IO, Any, Literal, Protocol

from pydantic import BaseModel

from harness.tools.workdir_sandbox import WorkdirSandbox, clean_env

MAX_BODY = 1500

# Prioridad: variable de entorno > navegador del sistema > Chromium headless de Playwright en caché.
_SYSTEM_BROWSERS = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable")
_PLAYWRIGHT_GLOB = "~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell*/chrome-headless-shell"


class MachineConfig(BaseModel):
    """Sección ``machine`` de la configuración. ``local`` es la única disponible por ahora."""

    kind: Literal["local"] = "local"


class ServerProcess(Protocol):
    """Servidor en primer plano lanzado en la máquina."""

    @property
    def returncode(self) -> int | None: ...
    def poll(self) -> int | None: ...
    def stop(self) -> None: ...


class Machine(Protocol):
    """Lo que el harness necesita de una máquina. Todas las rutas son de esa máquina."""

    kind: str
    workdir: Path
    # Entorno de archivos y terminal de las tools integradas (shell, read, write, edit).
    sandbox: Any

    def run(self, command: str, timeout: float) -> subprocess.CompletedProcess[str]:
        """Ejecuta un comando en el proyecto. Lanza ``subprocess.TimeoutExpired``."""
        ...

    def start_server(self, command: str, log: IO[bytes]) -> ServerProcess: ...

    def fetch(self, url: str, timeout: float = 5.0) -> tuple[int | None, str]:
        """GET desde la máquina: (código HTTP o None, cuerpo recortado)."""
        ...

    def run_browser(self, args: list[str], target: str) -> tuple[bytes | None, str]:
        """Captura una URL o un archivo del proyecto con Chromium: (PNG o None, log del navegador)."""
        ...


def find_browser() -> str | None:
    if os.environ.get("HARNESS_BROWSER"):
        return os.environ["HARNESS_BROWSER"]
    for name in _SYSTEM_BROWSERS:
        if path := shutil.which(name):
            return path
    candidates = sorted(glob.glob(os.path.expanduser(_PLAYWRIGHT_GLOB)))
    return candidates[-1] if candidates else None


class _LocalServer:
    def __init__(self, process: subprocess.Popen[bytes]):
        self._process = process

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    def poll(self) -> int | None:
        return self._process.poll()

    def stop(self) -> None:
        try:
            os.killpg(self._process.pid, signal.SIGTERM)
            self._process.wait(timeout=5)
        except ProcessLookupError:
            pass
        except subprocess.TimeoutExpired:
            os.killpg(self._process.pid, signal.SIGKILL)
            self._process.wait()


class LocalMachine:
    """Este equipo, con el usuario y el Docker de quien ejecuta el harness."""

    kind = "local"

    def __init__(self, workdir: Path):
        self.workdir = Path(workdir).resolve()
        self.sandbox = WorkdirSandbox(self.workdir)

    def run(self, command: str, timeout: float) -> subprocess.CompletedProcess[str]:
        process = subprocess.Popen(
            command, shell=True, cwd=self.workdir, env=clean_env(), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
            start_new_session=True,  # al agotar el tiempo se mata el árbol, no solo el shell
        )
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _LocalServer(process).stop()  # type: ignore[arg-type]
            process.communicate()
            raise
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)

    def start_server(self, command: str, log: IO[bytes]) -> ServerProcess:
        return _LocalServer(
            subprocess.Popen(
                ["sh", "-c", command],
                cwd=self.workdir,
                env=clean_env(),
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,  # grupo propio: se mata el árbol completo
            )
        )

    def fetch(self, url: str, timeout: float = 5.0) -> tuple[int | None, str]:
        # Sin proxy: es una petición a la propia máquina.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url, timeout=timeout) as resp:
                return resp.status, resp.read(MAX_BODY).decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            return err.code, err.read(MAX_BODY).decode("utf-8", "replace")
        except Exception as err:  # conexión rechazada, timeout, etc.
            return None, f"{type(err).__name__}: {err}"

    def run_browser(self, args: list[str], target: str) -> tuple[bytes | None, str]:
        browser = find_browser()
        if browser is None:
            return None, "No hay navegador headless disponible (instala Chromium o define HARNESS_BROWSER)."
        if not target.startswith(("http://", "https://", "file://")):
            path = self.workdir / target
            if not path.exists():
                return None, f"No existe el archivo: {path}"
            target = path.resolve().as_uri()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shot.png"
            proc = subprocess.run(
                [browser, *args, f"--user-data-dir={tmp}/profile", f"--screenshot={out}", target],
                capture_output=True, text=True, timeout=60,
            )
            return (out.read_bytes() if out.exists() else None), proc.stderr


def open_machine(workdir: Path, config: MachineConfig | None = None) -> Machine:
    """La máquina configurada, trabajando en ``workdir``."""
    config = config or MachineConfig()
    if config.kind == "local":
        return LocalMachine(workdir)
    raise ValueError(f"Máquina desconocida: {config.kind}")
