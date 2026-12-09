"""Verifica un proyecto ejecutándolo: lo instala limpio, pasa sus pruebas y arranca sus aplicaciones.

Todo ocurre donde corre el proyecto (su contenedor) y sobre una copia temporal, sin el `.venv` ni el
`node_modules` del agente: que «en su entorno funcione» es justo lo que no basta. El proyecto no se
modifica. Lo que no se puede comprobar se informa como «sin verificar», nunca como correcto.
"""

import ast
import json
import re
import shlex
import subprocess
import tempfile
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from harness.config.agent_config import FactorieConfig, TerminalPolicy
from harness.execution.runtime import DockerRuntime, LocalRuntime, Runtime
from harness.policies.hooks import evaluate_command
from harness.verification.compose import Stack, check_stacks, example_env
from harness.verification.files import read, walk
from harness.verification.report import Report
from harness.verification.stack import run_stack

TOTAL_SECONDS = 30 * 60
STACK_SECONDS = 25 * 60
INSTALL_SECONDS = 480
TEST_SECONDS = 300
START_SECONDS = 45
MAX_APPS = 20
MAX_ROUTES = 20
FIRST_PORT = 18100

_ASGI = {"FastAPI", "Starlette", "Litestar", "Quart"}
_FACTORY = re.compile(r"(create|make|build|get)_(app|application)")
# La descarga falló por la red del contenedor, no por el proyecto.
_NETWORK = re.compile(
    r"dns error|failed to lookup address|tunnel error|403 Forbidden|ENOTFOUND|EAI_AGAIN|ECONNREFUSED .*registry"
    r"|Could not connect to proxy|error sending request", re.I,
)
# Falta un servicio externo (base de datos, cola…) que aquí no se puede ofrecer.
_BACKEND = re.compile(
    r"ConnectionRefusedError|Connection refused|could not translate host name|Name or service not known"
    r"|Temporary failure in name resolution|ECONNREFUSED", re.I,
)


class Stopped(Exception):
    """El usuario detuvo la tarea."""


@dataclass
class Unit:
    """Un paquete de Python: la carpeta con su ``pyproject.toml`` o ``requirements.txt``."""

    path: Path
    prefix: str
    sync: str
    tests: list[Path] = field(default_factory=list)
    apps: list[tuple[Path, str, str]] = field(default_factory=list)  # archivo, variable, tipo


class Verifier:
    def __init__(
        self,
        runtime: Runtime,
        terminal: TerminalPolicy | None = None,
        registry: bool = False,
        should_stop: Callable[[], bool] = lambda: False,
        run_compose: bool = False,
    ):
        self.runtime = runtime
        self.root = Path(runtime.workdir).resolve()
        self.terminal = terminal or TerminalPolicy()
        self.registry = registry
        self.should_stop = should_stop
        self.run_compose = run_compose
        self.report = Report()
        self.copy = ""
        self.deadline = 0.0
        self.port = FIRST_PORT

    # ------------------------------------------------------------------ utilidades
    def _name(self, path: Path) -> str:
        relative = str(path.relative_to(self.root))
        return "raíz" if relative == "." else relative

    def _in_copy(self, path: Path) -> str:
        return shlex.quote(f"{self.copy}/{path.relative_to(self.root)}")

    def _exec(self, path: Path, command: str, timeout: float, env: dict[str, str] | None = None):
        """(código o None si agotó el tiempo, salida). Aplica la política de terminal del usuario."""
        self._checkpoint()
        blocked = self._blocked(command)
        if blocked:
            return -1, blocked
        exports = " ".join(f"{k}={shlex.quote(v)}" for k, v in (env or {}).items())
        try:
            result = self.runtime.run(
                f"cd {self._in_copy(path)} && {'env ' + exports + ' ' if exports else ''}{command} 2>&1",
                timeout=max(5, min(timeout, self.deadline - time.monotonic())),
            )
        except subprocess.TimeoutExpired:
            return None, f"No terminó en {int(timeout)} s."
        return result.returncode, (result.stdout + result.stderr)[-8000:].replace(self.copy, str(self.root))

    def _blocked(self, command: str) -> str:
        action, _ = evaluate_command(self.terminal, command)
        return "" if action == "allow" else "La política de terminal no permite ejecutar este comando sin aprobación."

    def _checkpoint(self) -> None:
        if self.should_stop():
            raise Stopped
        if time.monotonic() > self.deadline:
            raise TimeoutError

    def _record(self, name: str, command: str, code: int | None, output: str) -> bool:
        if code == 0:
            self.report.add(name, "ok", command=command)
            return True
        # Una descarga lenta no es un defecto del proyecto; unas pruebas que se cuelgan, sí.
        slow = code is None and name.startswith("Instalar")
        status = "skip" if slow or code == -1 or _NETWORK.search(output) else "fail"
        self.report.add(name, status, output, command)
        return False

    # -------------------------------------------------------------------- principal
    def run(self) -> Report:
        self.deadline = time.monotonic() + TOTAL_SECONDS
        files = walk(self.root)
        if not files:
            return self.report
        self._syntax(files)
        stacks = check_stacks(self.root, files, self.registry, self.report, self.run_compose)
        self._packages(files, stacks)
        if self.run_compose:
            self._compose(stacks)
        return self.report

    def _compose(self, stacks: list[Stack]) -> None:
        self.deadline = time.monotonic() + STACK_SECONDS
        for stack in stacks:
            name = f"Levantar {self._name(stack.file)} con Docker Compose"
            if self.report.failed:
                # Construir tarda minutos: primero lo que ya se sabe que está mal.
                self.report.add(name, "skip", "se probará cuando pase lo anterior")
                continue
            blocked = self._blocked("docker compose up --build")
            if blocked:
                self.report.add(name, "skip", blocked)
                continue
            try:
                run_stack(self.root, stack.file, self.report, self._checkpoint, self._probe_when_ready)
            except (TimeoutError, subprocess.TimeoutExpired):
                self.report.add(name, "skip", "se agotó el tiempo")
            except (OSError, ValueError) as error:
                self.report.add(name, "skip", f"no se pudo usar Docker: {error}")

    def _probe_when_ready(self, base: str) -> list[str]:
        limit = time.monotonic() + START_SECONDS
        while True:
            self._checkpoint()
            code, body = LocalRuntime(self.root).fetch(base + "/", timeout=3)
            if code is not None:
                return self._probe(base, LocalRuntime(self.root).fetch)
            if time.monotonic() > limit:
                # Otros errores son de un puerto que no habla HTTP (gRPC, métricas…).
                refused = re.match(r"URLError.*(refused|reset)|Connection|RemoteDisconnected", body)
                return ["el puerto publicado no responde"] if refused else []
            time.sleep(1)

    def _packages(self, files: list[Path], stacks: list[Stack]) -> None:
        units = self._python_units(files)
        others = [f for f in files if f.name in {"package.json", "go.mod", "Cargo.toml"}]
        if not units and not others:
            return
        try:
            # Con `tar` y no `cp`: hay que dejar fuera los entornos del agente.
            made = self.runtime.run(
                "d=$(mktemp -d /tmp/factorie-verify.XXXXXX) && tar -cf - --exclude=.venv --exclude=venv "
                "--exclude=node_modules --exclude=.git --exclude=__pycache__ --exclude=target . "
                '| tar -xf - -C "$d" && printf %s "$d"',
                timeout=120,
            )
            self.copy = made.stdout.strip()
            if made.returncode or not self.copy.startswith("/tmp/factorie-verify."):
                self.copy = ""
                self.report.add("Copia limpia del proyecto", "skip", made.stderr or "no se pudo crear")
                return
            backends = self._start_backends(stacks, units)
            for unit in units:
                self._python(unit, stacks, backends)
            for manifest in others:
                self._other(manifest)
        except TimeoutError:
            self.report.add(
                "Resto de comprobaciones", "skip", f"se agotó el tiempo ({TOTAL_SECONDS // 60} min)"
            )
        finally:
            if self.copy:
                self.runtime.run(f"rm -rf {shlex.quote(self.copy)}", timeout=120)
        if not any(u.tests for u in units) and any(u.apps for u in units):
            self.report.add("Pruebas automáticas", "fail", "El proyecto tiene aplicaciones pero ninguna prueba.")

    def _syntax(self, files: list[Path]) -> None:
        errors = []
        python = [f for f in files if f.suffix == ".py"]
        for file in python:
            try:
                ast.parse(read(file))
            except (SyntaxError, ValueError, RecursionError) as error:
                errors.append(f"{self._name(file)}: {error}")
        if python:
            self.report.add("Sintaxis de Python", "fail" if errors else "ok", "\n".join(errors[:20]))

    # ----------------------------------------------------------------------- Python
    def _python_units(self, files: list[Path]) -> list[Unit]:
        units: dict[Path, Unit] = {}
        for file in files:
            if file.name == "pyproject.toml":
                try:
                    data = tomllib.loads(read(file))
                except tomllib.TOMLDecodeError as error:
                    self.report.add(f"{self._name(file)} es válido", "fail", str(error))
                    continue
                if "project" in data:
                    flags = "--all-extras --all-groups"
                    units[file.parent] = Unit(file.parent, f"uv run {flags} ", f"uv sync {flags}")
        for file in files:
            if file.name == "requirements.txt" and file.parent not in units:
                extra = [
                    name for name in ("requirements-dev.txt", "requirements-test.txt", "dev-requirements.txt")
                    if (file.parent / name).is_file()
                ]
                prefix = "uv run --no-project " + "".join(
                    f"--with-requirements {name} " for name in ["requirements.txt", *extra]
                )
                units[file.parent] = Unit(file.parent, prefix, prefix + "python -c pass")

        def owner(file: Path) -> Unit:
            for folder in file.parents:
                if folder in units:
                    return units[folder]
                if folder == self.root:
                    break
            return units.setdefault(self.root, Unit(self.root, "uv run --no-project ", ""))

        for file in files:
            if file.suffix != ".py":
                continue
            if re.fullmatch(r"test_.*|.*_test", file.stem):
                owner(file).tests.append(file)
            elif file.name == "manage.py" and "django" in read(file):
                owner(file).apps.append((file, "", "django"))
            elif file.name != "conftest.py" and "tests" not in file.parts:
                for variable, kind in _find_apps(read(file)):
                    owner(file).apps.append((file, variable, kind))
        return [u for _, u in sorted(units.items()) if u.tests or u.apps]

    def _python(self, unit: Unit, stacks: list[Stack], backends: dict[str, str]) -> None:
        name = self._name(unit.path)
        if unit.sync:
            code, output = self._exec(unit.path, unit.sync, INSTALL_SECONDS)
            if not self._record(f"Instalar {name} desde cero", unit.sync, code, output):
                self.report.add(f"Pruebas y arranque de {name}", "skip", "no se pudo instalar")
                return
        env = self._environment(unit, stacks, backends)
        self._migrations(unit, env, backends)
        if unit.tests:
            # En un monorepo lo habitual es que el código compartido cuelgue de la raíz.
            folders = sorted({shlex.quote(str(t.parent.relative_to(unit.path))) for t in unit.tests})
            command = f"{unit.prefix}--with pytest python -m pytest -q -p no:cacheprovider {' '.join(folders)}"
            code, output = self._exec(unit.path, command, TEST_SECONDS, {"PYTHONPATH": self.copy, **env})
            self._record_tests(f"Pruebas de {name}", command, code, output, r"(\d+) passed")
        for app in unit.apps[:MAX_APPS]:
            self._app(unit, app, env, backends)

    def _record_tests(self, name: str, command: str, code: int | None, output: str, passed: str) -> None:
        last = next((line for line in reversed(output.splitlines()) if line.strip()), "")
        if code == 0 and not re.search(passed, output):
            self.report.add(name, "skip", "No se ejecutó ninguna prueba de verdad: " + last, command)
        elif code == 0:
            self.report.add(name, "ok", last, command)
        else:
            self._record(name, command, code, output)

    def _migrations(self, unit: Unit, env: dict[str, str], backends: dict[str, str]) -> None:
        if not (unit.path / "alembic.ini").is_file():
            return
        name, command = f"Migraciones de {self._name(unit.path)}", f"{unit.prefix}alembic upgrade head"
        if "postgres" not in backends and "postgres" in json.dumps(env) + read(unit.path / "alembic.ini"):
            self.report.add(name, "skip", "no hay PostgreSQL disponible en este entorno")
            return
        code, output = self._exec(unit.path, command, 120, {"PYTHONPATH": self.copy, **env})
        self._record(name, command, code, output)

    def _app(self, unit: Unit, app: tuple[Path, str, str], env: dict[str, str], backends: dict[str, str]) -> None:
        file, variable, kind = app
        name = f"Arrancar {self._name(file)}"
        env = {"PYTHONPATH": self.copy, **env}
        if kind == "django":
            command = f"{unit.prefix}python manage.py check"
            self._record(name, command, *self._exec(file.parent, command, 120, env))
            return
        first_error = ("", "")
        for cwd, module in _import_candidates(unit.path, file):
            self._checkpoint()
            self.port += 1
            project = "" if cwd == unit.path else f"--project {self._in_copy(unit.path)} "
            runner = unit.prefix.replace("uv run ", f"uv run {project}", 1)
            command = (
                f"{runner}flask --app {module}:{variable} run --port {self.port}" if kind == "wsgi"
                else f"{runner}uvicorn {module}:{variable} --host 127.0.0.1 --port {self.port}"
            )
            blocked = self._blocked(command)
            if blocked:
                self.report.add(name, "skip", blocked, command)
                return
            started, problems, log = self._serve(cwd, command, env)
            if started:
                detail = "\n".join(problems) + ("\n--- log ---\n" + log[-3000:] if problems else "")
                self.report.add(name, "fail" if problems else "ok", detail or "responde correctamente", command)
                return
            first_error = first_error if first_error[0] else (command, log)
        command, log = first_error
        external = _BACKEND.search(log) and not backends
        detail = "necesita un servicio externo que aquí no hay\n" if external else "No llegó a arrancar.\n"
        self.report.add(name, "skip" if external else "fail", detail + log, command)

    def _serve(self, cwd: Path, command: str, env: dict[str, str]) -> tuple[bool, list[str], str]:
        exports = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
        base = f"http://127.0.0.1:{self.port}"
        problems: list[str] = []
        with tempfile.TemporaryFile() as log:
            server = self.runtime.start_server(f"cd {self._in_copy(cwd)} && exec env {exports} {command}", log)
            ready = False
            try:
                limit = time.monotonic() + START_SECONDS
                while time.monotonic() < limit and server.poll() is None:
                    self._checkpoint()
                    if self.runtime.fetch(base + "/", timeout=2)[0] is not None:
                        ready = True
                        break
                    time.sleep(0.5)
                if ready:
                    problems = self._probe(base)
            finally:
                server.stop()
            log.seek(0)
            output = log.read().decode("utf-8", "replace")[-6000:]
        return ready, problems, output.replace(self.copy, str(self.root))

    def _probe(self, base: str, fetch=None) -> list[str]:
        """Pide las rutas GET sin parámetros: ninguna debe dar un error interno."""
        paths = ["/", "/health"]
        local = fetch is not None
        fetch = fetch or self.runtime.fetch
        # `fetch` recorta el cuerpo: el esquema se resume donde corre el proyecto.
        script = (
            "import json,sys,urllib.request as u\n"
            "s=json.load(u.build_opener(u.ProxyHandler({})).open(sys.argv[1]+'/openapi.json',timeout=10))\n"
            "print(json.dumps([p for p,m in s.get('paths',{}).items() if 'get' in m and '{' not in p and not "
            "any(a.get('required') for a in m['get'].get('parameters',[]))]))"
        )
        problems = []
        code, _ = fetch(base + "/openapi.json", timeout=10)
        if code == 200:
            runner = LocalRuntime(self.root) if local else self.runtime
            result = runner.run(f"python3 -c {shlex.quote(script)} {base}", timeout=30)
            try:
                paths += [p for p in json.loads(result.stdout) if p not in paths]
            except ValueError:
                pass
        elif code is None or code >= 500:
            problems.append(f"GET /openapi.json -> {code}")
        for path in paths[:MAX_ROUTES]:
            self._checkpoint()
            code, body = fetch(base + shlex.quote(path).strip("'"), timeout=10)
            # 502-504: un gateway cuyo servicio de detrás no está levantado aquí.
            if code is None or (code >= 500 and code not in {502, 503, 504}):
                problems.append(f"GET {path} -> {code or 'sin respuesta'} {body[:300]}")
        return problems

    # --------------------------------------------------------- base de datos y entorno
    def _start_backends(self, stacks: list[Stack], units: list[Unit]) -> dict[str, str]:
        """PostgreSQL y Redis reales dentro del contenedor, con el usuario y la base del proyecto."""
        if self.runtime.mode != "docker":
            return {}  # en el host podría haber bases de datos de verdad: no se toca nada
        envs = [s.env for stack in stacks for s in stack.services.values()]
        envs += [example_env(folder) for folder in {self.root, *(u.path for u in units)}]
        images = " ".join(s.image for stack in stacks for s in stack.services.values())
        text = json.dumps(envs)
        ready: dict[str, str] = {}

        databases = {
            (e.get("POSTGRES_USER") or "postgres", e.get("POSTGRES_DB") or e.get("POSTGRES_USER") or "postgres")
            for stack in stacks for s in stack.services.values() if "postgres" in s.image
            for e in [s.env]
        }
        for url in re.findall(r"postgres(?:ql)?(?:\+\w+)?://[^\s\"'\\]+", text):
            try:
                parts = urlsplit(url)
                databases.add((parts.username or "postgres", parts.path.strip("/") or parts.username or "postgres"))
            except ValueError:
                continue
        for user, database in sorted(databases):
            if not all(re.fullmatch(r"[A-Za-z_][\w-]{0,62}", v) for v in (user, database)):
                continue
            result = self.runtime.run(f"factorie-postgres --fresh {user} {database}", timeout=90)
            if result.returncode == 0:
                ready["postgres"] = "127.0.0.1"
        if "redis" in images or "redis://" in text:
            started = "redis-cli ping 2>/dev/null | grep -q PONG || redis-server --daemonize yes --bind 127.0.0.1 --save '' >/dev/null"
            if self.runtime.run(started, timeout=30).returncode == 0:
                ready["redis"] = "127.0.0.1"
        return ready

    def _environment(self, unit: Unit, stacks: list[Stack], backends: dict[str, str]) -> dict[str, str]:
        """Variables del servicio en Compose (o de ``.env.example``) apuntando a este contenedor."""
        if self.runtime.mode != "docker":
            return {}
        env = example_env(self.root) | example_env(unit.path)
        hosts = set()
        for stack in stacks:
            hosts |= set(stack.services)
            for service in stack.services.values():
                if unit.path in {service.context, service.dockerfile.parent if service.dockerfile else None}:
                    env |= service.env
        for host in sorted(hosts, key=len, reverse=True):
            pattern = re.compile(rf"(?<=[/@]){re.escape(host)}(?=[:/]|$)")
            env = {k: "127.0.0.1" if v == host else pattern.sub("127.0.0.1", v) for k, v in env.items()}
        return {k: v for k, v in env.items() if k not in {"PATH", "HOME", "PYTHONPATH", "LD_PRELOAD"}}

    # ------------------------------------------------------------------------- otros
    def _other(self, manifest: Path) -> None:
        folder, name = manifest.parent, self._name(manifest.parent)
        if manifest.name == "package.json":
            self._node(manifest)
            return
        if manifest.name == "go.mod":
            tool, commands, passed = "go", ["go build ./...", "go test ./..."], r"^ok\s"
        else:
            tool, commands, passed = "cargo", ["cargo build", "cargo test"], r"[1-9]\d* passed"
        if self.runtime.run(f"command -v {tool}", timeout=20).returncode != 0:
            self.report.add(f"Compilar y probar {name} ({tool})", "skip", f"`{tool}` no está instalado en este entorno")
            return
        build, test = commands
        if self._record(f"Compilar {name}", build, *self._exec(folder, build, INSTALL_SECONDS)):
            code, output = self._exec(folder, test, TEST_SECONDS)
            self._record_tests(f"Pruebas de {name}", test, code, output, f"(?m){passed}")

    def _node(self, manifest: Path) -> None:
        folder, name = manifest.parent, self._name(manifest.parent)
        try:
            scripts = json.loads(read(manifest)).get("scripts") or {}
        except (ValueError, AttributeError) as error:
            self.report.add(f"{self._name(manifest)} es válido", "fail", str(error))
            return
        install = "npm ci --no-audit --no-fund" if (folder / "package-lock.json").is_file() else (
            "npm install --no-audit --no-fund"
        )
        if not self._record(f"Instalar {name} desde cero", install, *self._exec(folder, install, INSTALL_SECONDS)):
            return
        if "build" in scripts:
            self._record(f"Compilar {name}", "npm run build", *self._exec(folder, "npm run build", INSTALL_SECONDS))
        if "test" in scripts and "no test specified" not in scripts["test"]:
            code, output = self._exec(folder, "npm test", TEST_SECONDS, {"CI": "true"})
            self._record("Pruebas de " + name, "npm test", code, output)


def verify(runtime: Runtime, config: FactorieConfig, should_stop: Callable[[], bool] = lambda: False) -> Report:
    """Verifica según el modo de ejecución.

    En modo ``local`` el agente trabaja en la máquina del usuario, pero las pruebas siguen yendo a un
    contenedor: en el host usarían por error las bases de datos de otros proyectos. Lo que sí se hace en
    el host es levantar el Compose, con recursos propios.
    """
    online = config.sandbox.network != "none"
    if runtime.mode == "docker":
        return Verifier(runtime, config.terminal, online, should_stop).run()
    try:
        isolated = DockerRuntime(runtime.workdir, config.sandbox.model_copy(update={"mode": "docker"}))
        started = isolated.ensure()
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        report = Report()
        report.add("Verificación automática", "skip", f"necesita Docker para no tocar tus bases de datos: {error}")
        return report
    try:
        return Verifier(isolated, config.terminal, online, should_stop, run_compose=True).run()
    finally:
        if started:
            isolated.stop()


def _find_apps(source: str) -> list[tuple[str, str]]:
    """Variables del módulo que son una aplicación web: [(nombre, "asgi" | "wsgi")]."""
    if not any(hint in source for hint in (*_ASGI, "Flask", "_app(", "_application(")):
        return []
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return []
    found = []
    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        value = getattr(node, "value", None)
        if not isinstance(target, ast.Name) or not isinstance(value, ast.Call):
            continue
        function = value.func.attr if isinstance(value.func, ast.Attribute) else getattr(value.func, "id", "")
        if function == "Flask" or (_FACTORY.fullmatch(function) and "flask" in source.lower()):
            found.append((target.id, "wsgi"))
        elif function in _ASGI or (_FACTORY.fullmatch(function) and target.id in {"app", "application", "api"}):
            found.append((target.id, "asgi"))
    return found


def _import_candidates(unit: Path, file: Path) -> list[tuple[Path, str]]:
    """Formas razonables de importar el archivo: (carpeta desde la que se lanza, módulo)."""
    parts = list(file.relative_to(unit).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    start = max((i + 1 for i, p in enumerate(parts[:-1]) if not p.isidentifier()), default=0)
    starts = [start]
    if parts[start:start + 1] == ["src"] and len(parts) > start + 1:
        starts.append(start + 1)
    if len(parts) - 1 not in starts:
        starts.append(len(parts) - 1)  # desde su propia carpeta: `uvicorn main:app`
    return [(unit.joinpath(*parts[:i]), ".".join(parts[i:])) for i in starts if i < len(parts)]
