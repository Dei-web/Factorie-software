"""Dónde se ejecuta un proyecto: en su contenedor Docker o, si se pide expresamente, en el host.

Toda ejecución de código del proyecto (tools, hooks, servidores) pasa por un ``Runtime``; ninguna
tool debe lanzar procesos por su cuenta. El harness controla Docker con la CLI desde el host y el
agente nunca ve el socket. El estado de los contenedores no se duplica en la base de datos: se
consulta a Docker, que los identifica por nombre y labels.
"""

import atexit
import glob
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any, Protocol
from uuid import uuid4

from harness.config.settings import GENERATED_PROJECTS_DIR
from harness.execution.policy import RuntimePolicy
from harness.tools.workdir_sandbox import WorkdirSandbox, clean_env

IMAGE_DIR = Path(__file__).parent / "image"
NETWORK = "factorie-sandbox"
_PROXY_URL = "http://127.0.0.1:3128"  # puente de image/entrypoint.sh
_EXEC_ID = "FACTORIE_EXEC_ID"
MAX_BODY = 1500


# Prioridad: variable de entorno > navegador del sistema > Chromium headless de Playwright en caché.
_SYSTEM_BROWSERS = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable")
_PLAYWRIGHT_GLOB = "~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell*/chrome-headless-shell"


def find_browser() -> str | None:
    """Navegador del host (solo modo local)."""
    if os.environ.get("HARNESS_BROWSER"):
        return os.environ["HARNESS_BROWSER"]
    for name in _SYSTEM_BROWSERS:
        if path := shutil.which(name):
            return path
    candidates = sorted(glob.glob(os.path.expanduser(_PLAYWRIGHT_GLOB)))
    return candidates[-1] if candidates else None


class ServerProcess(Protocol):
    """Servidor en primer plano lanzado por ``server_check``."""

    @property
    def returncode(self) -> int | None: ...
    def poll(self) -> int | None: ...
    def stop(self) -> None: ...


class Runtime(Protocol):
    mode: str
    workdir: Path
    sandbox: Any

    def ensure(self) -> bool:
        """Deja el entorno listo para ejecutar (idempotente)."""

    def run(self, command: str, timeout: float) -> subprocess.CompletedProcess[str]:
        """Ejecuta un comando en el proyecto. Lanza ``subprocess.TimeoutExpired``."""
        ...

    def start_server(self, command: str, log: IO[bytes]) -> ServerProcess: ...

    def fetch(self, url: str, timeout: float = 5.0) -> tuple[int | None, str]:
        """GET desde donde corre el proyecto: (código HTTP o None, cuerpo recortado)."""
        ...

    def run_browser(self, args: list[str], target: str) -> tuple[bytes | None, str]:
        """Captura una URL o un archivo del proyecto con Chromium: (PNG o None, log del navegador)."""
        ...

    def stop(self) -> None: ...


# ------------------------------------------------------------------------------- host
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


class LocalRuntime:
    """Sin aislamiento: ejecuta en el host con los permisos del usuario."""

    mode = "local"

    def __init__(self, workdir: Path):
        self.workdir = Path(workdir).resolve()
        self.sandbox = WorkdirSandbox(self.workdir)

    def ensure(self) -> bool:
        return False

    def run(self, command: str, timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            command, shell=True, cwd=self.workdir, env=clean_env(),
            capture_output=True, text=True, errors="replace", timeout=timeout,
        )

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
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (solo localhost)
                return resp.status, resp.read(MAX_BODY).decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            return err.code, err.read(MAX_BODY).decode("utf-8", "replace")
        except Exception as err:  # conexión rechazada, timeout, etc.
            return None, f"{type(err).__name__}: {err}"

    def run_browser(self, args: list[str], target: str) -> tuple[bytes | None, str]:
        browser = find_browser()
        if browser is None:
            return None, "No hay navegador headless disponible (define HARNESS_BROWSER)."
        if not target.startswith(("http://", "https://", "file://")):
            path = self.workdir / target
            if not path.exists():
                return None, f"No existe el archivo: {path}"
            target = path.resolve().as_uri()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shot.png"
            proc = subprocess.run(
                [browser, *args, f"--screenshot={out}", target], capture_output=True, text=True, timeout=60
            )
            return (out.read_bytes() if out.exists() else None), proc.stderr

    def stop(self) -> None:
        pass


# ----------------------------------------------------------------------------- Docker
def _docker(*args: str, check: bool = True, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            ["docker", *args], capture_output=True, text=True, errors="replace", timeout=timeout
        )
    except FileNotFoundError as error:
        raise RuntimeError("Docker no está instalado o no está en el PATH (docs/sandbox.md).") from error
    if check and result.returncode != 0:
        raise RuntimeError(f"Falló `docker {args[0]}`: {result.stderr.strip()}")
    return result


_image_lock = threading.Lock()


def image_tag() -> str:
    uid, gid = os.getuid(), os.getgid()
    digest = hashlib.sha256(f"{uid}:{gid}".encode())
    for file in ("Dockerfile", "entrypoint.sh", "factorie-postgres.sh", "proxy.py"):
        digest.update((IMAGE_DIR / file).read_bytes())
    return f"factorie-sandbox:{digest.hexdigest()[:12]}"


def ensure_image() -> str:
    """Etiqueta de la imagen de los proyectos; la construye si no existe."""
    uid, gid = os.getuid(), os.getgid()
    if uid == 0:
        raise RuntimeError("No ejecutes el harness como root: los contenedores usan tu mismo usuario.")
    image = image_tag()
    with _image_lock:
        if _docker("image", "inspect", image, check=False).returncode != 0:
            # Distingue «falta la imagen» de «no hay daemon», que da un error más claro.
            _docker("version", "--format", "{{.Server.Version}}")
            print("Construyendo la imagen de los proyectos (solo la primera vez, unos minutos)…", flush=True)
            _docker(
                "build", "-t", image,
                "--build-arg", f"HOST_UID={uid}", "--build-arg", f"HOST_GID={gid}",
                str(IMAGE_DIR),
                timeout=1800,
            )
    return image


def _ensure_network() -> None:
    if _docker("network", "inspect", NETWORK, check=False).returncode == 0:
        return
    # icc=false: los contenedores de distintos proyectos no pueden hablar entre sí.
    created = _docker(
        "network", "create", "-o", "com.docker.network.bridge.enable_icc=false", NETWORK, check=False
    )
    if created.returncode != 0 and "already exists" not in created.stderr:
        raise RuntimeError(f"No se pudo crear la red {NETWORK}: {created.stderr.strip()}")


def _hardening(memory: str, cpus: float, pids: int) -> list[str]:
    return [
        "--init",
        "--user", f"{os.getuid()}:{os.getgid()}",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        f"--memory={memory}",
        f"--memory-swap={memory}",  # sin swap extra: el límite es el real
        f"--cpus={cpus}",
        f"--pids-limit={pids}",
    ]


def _proxy_name(image: str, domains: list[str]) -> str:
    """Un proxy por lista de dominios: cambiarla crea otro y no corta a quien use el anterior."""
    digest = hashlib.sha256(json.dumps([image, domains]).encode()).hexdigest()
    return f"factorie-proxy-{digest[:12]}"


_proxies_used: set[str] = set()


def ensure_proxy(image: str, domains: list[str]) -> None:
    """Contenedor con la única salida a Internet de los proyectos en red controlada. Comparte con
    ellos un volumen (de solo lectura en su lado) donde está el socket; no comparten red."""
    name = _proxy_name(image, domains)
    _proxies_used.add(name)
    state = _docker("container", "inspect", "-f", "{{.State.Running}}", name, check=False)
    if state.stdout.strip() == "true":
        return
    _ensure_network()
    _docker("volume", "create", "--label", "factorie.proxy=true", name)
    started = _docker(
        "run", "-d", "--rm", "--name", name,
        "--label", "factorie.proxy=true",
        *_hardening("256m", 1.0, 64),
        "--read-only",
        "--log-opt", "max-size=1m", "--log-opt", "max-file=1",
        f"--network={NETWORK}",
        "--mount", f"type=volume,src={name},dst=/run/factorie",
        image, "python3", "/opt/factorie/proxy.py", "/run/factorie/proxy.sock", *domains,
        check=False,
    )
    if started.returncode != 0 and "already in use" not in started.stderr:
        raise RuntimeError(f"No se pudo arrancar el proxy de salida: {started.stderr.strip()}")
    probe = "import socket; socket.socket(socket.AF_UNIX).connect('/run/factorie/proxy.sock')"
    for _ in range(40):
        if _docker("exec", name, "python3", "-c", probe, check=False).returncode == 0:
            return
        time.sleep(0.25)
    raise RuntimeError(f"El proxy de salida {name} no responde.")


def _policy_args(policy: RuntimePolicy, image: str) -> list[str]:
    """Opciones de ``docker run`` que aplican la política (sin el montaje del proyecto)."""
    args = [
        *_hardening(policy.memory, policy.cpus, policy.pids),
        "--shm-size=512m",  # Chromium
        "--log-driver=none",
    ]
    if policy.network == "open":
        args.append(f"--network={NETWORK}")
    else:
        args.append("--network=none")
    if policy.network == "controlled":
        args += [
            "--mount", f"type=volume,src={_proxy_name(image, policy.allowed_domains)},dst=/run/factorie,readonly",
            "-e", "FACTORIE_PROXY_SOCKET=/run/factorie/proxy.sock",
            "-e", "NODE_USE_ENV_PROXY=1",
            "-e", f"PLAYWRIGHT_MCP_PROXY_SERVER={_PROXY_URL}",
            "-e", "PLAYWRIGHT_MCP_PROXY_BYPASS=localhost,127.0.0.1",
        ]
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            args += ["-e", f"{name}={_PROXY_URL}"]
        for name in ("NO_PROXY", "no_proxy"):
            args += ["-e", f"{name}=localhost,127.0.0.1,::1"]
    for name in policy.env_passthrough:
        if name in os.environ:
            args += ["-e", name]  # sin valor: Docker lo toma del entorno, no queda en la línea de comandos
    return args


def _prepare_network(policy: RuntimePolicy, image: str) -> None:
    if policy.network == "controlled":
        ensure_proxy(image, policy.allowed_domains)
    elif policy.network == "open":
        _ensure_network()


def one_shot_command(policy: RuntimePolicy, command: list[str], env: dict[str, str]) -> list[str]:
    """Comando que ejecuta algo con la misma política pero sin proyecto, en un contenedor de usar y tirar.
    ``env`` solo aporta nombres: los valores deben estar en el entorno del proceso ``docker``."""
    image = ensure_image()
    _prepare_network(policy, image)
    names = [arg for name in env for arg in ("-e", name)]
    return [_docker_path(), "run", "--rm", "-i", *_policy_args(policy, image), *names, image, *command]


def _docker_path() -> str:
    return shutil.which("docker") or "docker"


class _Execution:
    """Un ``docker exec`` marcado con una variable de entorno que heredan todos sus hijos."""

    def __init__(self) -> None:
        self.id = uuid4().hex
        self.env = {_EXEC_ID: self.id}
        self.finished = False


class _DockerServer:
    def __init__(self, runtime: "DockerRuntime", execution: _Execution, process: subprocess.Popen[bytes]):
        self._runtime = runtime
        self._execution = execution
        self._process = process

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    def poll(self) -> int | None:
        return self._process.poll()

    def stop(self) -> None:
        self._runtime.kill(self._execution.id)
        try:
            self._process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()


class DockerRuntime:
    """Contenedor persistente de un proyecto. Solo ve la carpeta del proyecto, montada en la misma
    ruta absoluta que en el host para que las rutas de prompts, sesiones y panel coincidan."""

    mode = "docker"

    def __init__(self, workdir: Path, policy: RuntimePolicy):
        self.workdir = Path(workdir).resolve()
        if self.workdir.parent != GENERATED_PROJECTS_DIR.resolve():
            raise RuntimeError(f"Solo se pueden montar proyectos de {GENERATED_PROJECTS_DIR}: {self.workdir}")
        self.policy = policy
        slug = re.sub(r"[^a-z0-9]+", "-", self.workdir.name.lower()).strip("-")[:40]
        suffix = hashlib.sha256(str(self.workdir).encode()).hexdigest()[:8]
        self.container = f"factorie-{slug}-{suffix}"
        self._active: set[str] = set()
        self._services: set[str] = set()  # servidores MCP: viven hasta que se para el contenedor
        self.sandbox = self._make_sandbox()

    def _make_sandbox(self):
        from harness.execution.sandbox import ProjectDockerSandbox

        return ProjectDockerSandbox(self)

    # ------------------------------------------------------------------ ciclo de vida
    def _run_args(self, image: str) -> list[str]:
        return [
            *_policy_args(self.policy, image),
            "--mount", f"type=bind,src={self.workdir},dst={self.workdir}",
            "-w", str(self.workdir),
            image,
        ]

    def _fingerprint(self, image: str) -> str:
        values = [os.environ.get(name, "") for name in self.policy.env_passthrough]
        return hashlib.sha256(json.dumps([self._run_args(image), values]).encode()).hexdigest()

    def status(self) -> dict[str, Any]:
        """Estado real según Docker, sin arrancar ni construir nada."""
        _docker("version", "--format", "{{.Server.Version}}")  # error claro si no hay daemon
        inspected = _docker("container", "inspect", self.container, check=False)
        if inspected.returncode != 0:
            return {"state": "missing", "outdated": False, "started_at": None}
        info = json.loads(inspected.stdout)[0]
        running = info["State"]["Running"]
        return {
            "state": "running" if running else "stopped",
            # La política o la imagen cambiaron: se recreará en el próximo uso.
            "outdated": (info["Config"]["Labels"] or {}).get("factorie.config") != self._fingerprint(image_tag()),
            "started_at": info["State"]["StartedAt"] if running else None,
        }

    def stats(self) -> dict[str, str] | None:
        result = _docker("stats", "--no-stream", "--format", "{{json .}}", self.container, check=False)
        if result.returncode != 0 or not result.stdout.strip():
            return None
        raw = json.loads(result.stdout)
        return {"cpu": raw["CPUPerc"], "memory": raw["MemUsage"], "pids": raw["PIDs"]}

    def ensure(self) -> bool:
        """Devuelve True si hubo que arrancarlo o crearlo."""
        image = ensure_image()
        _prepare_network(self.policy, image)
        fingerprint = self._fingerprint(image)

        inspected = _docker("container", "inspect", self.container, check=False)
        if inspected.returncode == 0:
            info = json.loads(inspected.stdout)[0]
            if (info["Config"]["Labels"] or {}).get("factorie.config") == fingerprint:
                if not info["State"]["Running"]:
                    _docker("start", self.container)
                    return True
                return False
            # Cambió la imagen o la política: se recrea. El proyecto está en el host, no se pierde.
            _docker("rm", "-f", self.container)

        self.workdir.mkdir(parents=True, exist_ok=True)
        _docker(
            "run", "-d", "--name", self.container,
            "--label", "factorie.managed=true",
            "--label", f"factorie.workdir={self.workdir}",
            "--label", f"factorie.config={fingerprint}",
            *self._run_args(image),
        )
        return True

    def stop(self) -> None:
        """Para el contenedor, salvo que otro proceso del harness esté ejecutando algo en él."""
        self.kill_all()
        for _ in range(5):  # Docker tarda un instante en olvidar lo que se acaba de matar
            state = _docker("container", "inspect", "-f", "{{json .ExecIDs}}", self.container, check=False)
            if state.returncode != 0:
                return
            if not json.loads(state.stdout):
                _docker("stop", "-t", "3", self.container, check=False)
                return
            time.sleep(0.2)

    def kill_all(self) -> None:
        for exec_id in [*self._active, *self._services]:
            self.kill(exec_id)

    # ---------------------------------------------------------------------- ejecución
    @contextmanager
    def tracked_exec(self) -> Iterator[_Execution]:
        execution = _Execution()
        self._active.add(execution.id)
        try:
            yield execution
        finally:
            if not execution.finished:
                self.kill(execution.id)
            self._active.discard(execution.id)

    def kill(self, exec_id: str) -> None:
        """Mata dentro del contenedor todos los procesos de una ejecución, aunque se hayan desligado."""
        script = (
            "for p in /proc/[0-9]*; do "
            f"grep -qsz '^{_EXEC_ID}={exec_id}$' $p/environ && kill -9 ${{p#/proc/}} 2>/dev/null; done; true"
        )
        try:
            _docker("exec", self.container, "sh", "-c", script, check=False, timeout=15)
        except subprocess.TimeoutExpired:
            pass
        self._active.discard(exec_id)

    def _exec_args(self, command: str, execution: _Execution) -> list[str]:
        return [
            "docker", "exec", "-w", str(self.workdir), "-e", f"{_EXEC_ID}={execution.id}",
            self.container, "sh", "-c", command,
        ]

    def service_command(self, command: list[str], env: dict[str, str]) -> list[str]:
        """Como ``one_shot_command``, pero dentro del contenedor del proyecto (servidores MCP)."""
        execution = _Execution()
        self._services.add(execution.id)
        names = [arg for name in env for arg in ("-e", name)]
        return [
            _docker_path(), "exec", "-i", "-w", str(self.workdir),
            "-e", f"{_EXEC_ID}={execution.id}", *names, self.container, *command,
        ]

    def run_browser(self, args: list[str], target: str) -> tuple[bytes | None, str]:
        # Ruta absoluta: el proyecto puede anteponer binarios propios en el PATH. Sin el sandbox de
        # Chromium, que necesita privilegios que el contenedor no tiene; el límite es el contenedor.
        script = (
            'd=$(mktemp -d); trap \'rm -rf "$d"\' EXIT; '
            '/usr/bin/chromium --no-sandbox --user-data-dir="$d/profile" --screenshot="$d/shot.png" "$@" >&2; '
            'cat "$d/shot.png" 2>/dev/null'
        )
        if self.policy.network == "controlled":
            args = [*args, f"--proxy-server={_PROXY_URL}"]
        if not target.startswith(("http://", "https://", "file://")):
            path = self.workdir / target
            if _docker("exec", self.container, "test", "-f", str(path), check=False).returncode != 0:
                return None, f"No existe el archivo: {path}"
            target = path.as_uri()
        with self.tracked_exec() as execution:
            command = self._exec_args("", execution)[:-1]
            result = subprocess.run([*command, script, "sh", *args, target], capture_output=True, timeout=60)
            execution.finished = True
        image = result.stdout if result.stdout.startswith(b"\x89PNG") else None
        return image, result.stderr.decode("utf-8", "replace")

    def run(self, command: str, timeout: float) -> subprocess.CompletedProcess[str]:
        with self.tracked_exec() as execution:
            result = subprocess.run(
                self._exec_args(command, execution),
                capture_output=True, text=True, errors="replace", timeout=timeout,
            )
            execution.finished = True
            return result

    def start_server(self, command: str, log: IO[bytes]) -> ServerProcess:
        execution = _Execution()
        self._active.add(execution.id)
        process = subprocess.Popen(
            self._exec_args(command, execution),
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True,
        )
        return _DockerServer(self, execution, process)

    def fetch(self, url: str, timeout: float = 5.0) -> tuple[int | None, str]:
        # El cuerpo sale por stdout (recortado dentro) y el código HTTP por stderr.
        script = f'curl -sL -m "$2" -w "%{{stderr}}%{{http_code}}" -- "$1" | head -c {MAX_BODY}'
        try:
            result = _docker(
                "exec", self.container, "sh", "-c", script, "sh", url, str(timeout),
                check=False, timeout=timeout + 10,
            )
        except subprocess.TimeoutExpired:
            return None, "Tiempo de espera agotado"
        code = result.stderr.strip()[-3:]
        if not code.isdigit() or code == "000":
            return None, "Sin respuesta del servidor"
        return int(code), result.stdout


# --------------------------------------------------------------------------- registro
# Puede haber varios para un mismo contenedor: el del agente y el de la vista previa del panel.
_runtimes: list[DockerRuntime] = []


def check_backend(policy: RuntimePolicy) -> None:
    """Falla pronto y con un mensaje claro. Nunca se pasa a modo local si Docker no funciona."""
    if policy.mode == "docker":
        ensure_image()


def create_runtime(workdir: Path, policy: RuntimePolicy) -> Runtime:
    if policy.mode == "local":
        return LocalRuntime(workdir)
    return open_container(workdir, policy)


def open_container(workdir: Path, policy: RuntimePolicy) -> DockerRuntime:
    """Contenedor listo para usar; se parará al terminar el proceso."""
    runtime = DockerRuntime(workdir, policy)
    runtime.ensure()
    _runtimes.append(runtime)
    return runtime


def stop_container(runtime: DockerRuntime) -> None:
    """Para el contenedor y todo lo que este proceso tenga en él. Falla si lo usa otro proceso."""
    for other in _runtimes:
        if other.container == runtime.container:
            other.kill_all()
    runtime.stop()
    if runtime.status()["state"] == "running":
        raise RuntimeError("Otro proceso (CLI, Telegram u otra vista previa) está usando este contenedor.")


def recreate_container(workdir: Path, policy: RuntimePolicy) -> None:
    """Contenedor nuevo. Se pierde lo instalado fuera de la carpeta del proyecto."""
    runtime = DockerRuntime(workdir, policy)
    stop_container(runtime)
    _docker("rm", "-f", runtime.container, check=False)
    open_container(workdir, policy)


def blocked_domains(policy: RuntimePolicy) -> list[dict[str, Any]]:
    """Dominios que el proxy ha rechazado desde que arrancó, en todos los proyectos."""
    if policy.mode != "docker" or policy.network != "controlled":
        return []
    logs = _docker("logs", _proxy_name(image_tag(), policy.allowed_domains), check=False)
    counts: dict[str, int] = {}
    for host in re.findall(r"^DENEGADO destino no permitido: ([A-Za-z0-9.-]+):443$", logs.stdout, re.M):
        counts[host.lower()] = counts.get(host.lower(), 0) + 1
    return [{"domain": host, "count": n} for host, n in sorted(counts.items(), key=lambda item: -item[1])[:30]]


def _stop_idle_proxies() -> None:
    """Para los proxies que ningún proyecto en marcha usa y borra los volúmenes sin dueño."""
    proxies = _docker("ps", "--filter", "label=factorie.proxy=true", "--format", "{{.Names}}").stdout.split()
    for name in proxies:
        users = _docker("ps", "--filter", f"volume={name}", "--format", "{{.Names}}").stdout.split()
        if users == [name]:
            _docker("rm", "-f", name, check=False)  # no guarda estado
    dangling = ("--filter", "dangling=true", "--filter", "label=factorie.proxy=true")
    for volume in _docker("volume", "ls", "-q", *dangling).stdout.split():
        _docker("volume", "rm", volume, check=False)


def stop_all() -> None:
    """Para los contenedores que usó este proceso (los proyectos siguen en disco)."""
    if not _runtimes and not _proxies_used:
        return
    while _runtimes:
        runtime = _runtimes.pop()
        try:
            runtime.stop()
        except Exception as error:
            print(f"No se pudo parar {runtime.container}: {error}")
    _proxies_used.clear()
    try:
        _stop_idle_proxies()
    except Exception as error:
        print(f"No se pudo parar el proxy de salida: {error}")


atexit.register(stop_all)
