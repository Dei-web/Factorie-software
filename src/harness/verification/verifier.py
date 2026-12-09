"""Verifica un proyecto ejecutándolo en su máquina: lo instala limpio, pasa sus pruebas, arranca sus
aplicaciones y levanta su Docker Compose.

Instalación, pruebas y arranque usan una copia temporal sin el `.venv` ni el `node_modules` del agente: que
«en su entorno funcione» es justo lo que no basta. Las bases de datos y demás servicios son los del Compose
real del proyecto, que se levanta con su nombre y se deja en marcha. Lo que no se puede comprobar se informa
como «sin verificar», nunca como correcto.
"""

import ast
import fcntl
import hashlib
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

from harness.config.agent_config import FactorieConfig, TerminalPolicy
from harness.execution.machine import Machine
from harness.policies.hooks import evaluate_command
from harness.verification.compose import Stack, check_stacks, example_env
from harness.verification.files import read, walk
from harness.verification.report import Report
from harness.verification.stack import run_stack, start_services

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
# La descarga falló por la red, no por el proyecto.
_NETWORK = re.compile(
    r"dns error|failed to lookup address|tunnel error|403 Forbidden|ENOTFOUND|EAI_AGAIN|ECONNREFUSED .*registry"
    r"|Could not connect to proxy|error sending request", re.I,
)
# Falta un servicio externo (base de datos, cola…) que no está en marcha.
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
        machine: Machine,
        terminal: TerminalPolicy | None = None,
        should_stop: Callable[[], bool] = lambda: False,
        run_compose: bool = True,
    ):
        self.machine = machine
        self.root = Path(machine.workdir).resolve()
        self.terminal = terminal or TerminalPolicy()
        self.should_stop = should_stop
        self.run_compose = run_compose
        self.ports: dict[str, dict[int, int]] = {}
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
            result = self.machine.run(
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
        stacks = check_stacks(self.root, files, True, self.report, self.run_compose)
        self._services(stacks)
        self._packages(files, stacks)
        if self.run_compose:
            self._compose(stacks)
        return self.report

    def _services(self, stacks: list[Stack]) -> None:
        """Base de datos, Redis… del Compose del proyecto, para que migraciones y pruebas los usen."""
        if not stacks or self._blocked("docker compose up -d"):
            return
        self.deadline = time.monotonic() + TOTAL_SECONDS
        for stack in stacks:
            try:
                self.ports |= start_services(self.root, stack, self.report, self._checkpoint)
            except (TimeoutError, subprocess.TimeoutExpired):
                self.report.add(f"Servicios de {self._name(stack.file)}", "skip", "se agotó el tiempo")
            except (OSError, ValueError) as error:
                self.report.add(f"Servicios de {self._name(stack.file)}", "skip", f"no se pudo usar Docker: {error}")

    def _compose(self, stacks: list[Stack]) -> None:
        self.deadline = time.monotonic() + STACK_SECONDS
        for stack in stacks:
            name = f"Levantar {self._name(stack.file)} con Docker Compose"
            if self.report.failed:
                # Construir tarda minutos: primero lo que ya se sabe que está mal.
                self.report.add(name, "skip", "se probará cuando pase lo anterior")
                continue
            blocked = self._blocked("docker compose up -d --build")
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
            code, body = self.machine.fetch(base + "/", timeout=3)
            if code is not None:
                return self._probe(base)
            if not re.search(r"refused", body):
                return []  # responde, pero no habla HTTP (base de datos, gRPC…)
            if time.monotonic() > limit:
                return ["el puerto publicado no responde"]
            time.sleep(1)

    def _packages(self, files: list[Path], stacks: list[Stack]) -> None:
        units = self._python_units(files)
        others = [f for f in files if f.name in {"package.json", "go.mod", "Cargo.toml"}]
        if not units and not others:
            return
        try:
            # Con `tar` y no `cp`: hay que dejar fuera los entornos del agente.
            made = self.machine.run(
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
            for unit in units:
                self._python(unit, stacks)
            for manifest in others:
                self._other(manifest)
        except TimeoutError:
            self.report.add(
                "Resto de comprobaciones", "skip", f"se agotó el tiempo ({TOTAL_SECONDS // 60} min)"
            )
        finally:
            if self.copy:
                self.machine.run(f"rm -rf {shlex.quote(self.copy)}", timeout=120)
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

    def _python(self, unit: Unit, stacks: list[Stack]) -> None:
        name = self._name(unit.path)
        if unit.sync:
            code, output = self._exec(unit.path, unit.sync, INSTALL_SECONDS)
            if not self._record(f"Instalar {name} desde cero", unit.sync, code, output):
                self.report.add(f"Pruebas y arranque de {name}", "skip", "no se pudo instalar")
                return
        env = self._environment(unit, stacks)
        self._migrations(unit, env, stacks)
        if unit.tests:
            # En un monorepo lo habitual es que el código compartido cuelgue de la raíz.
            folders = sorted({shlex.quote(str(t.parent.relative_to(unit.path))) for t in unit.tests})
            command = f"{unit.prefix}--with pytest python -m pytest -q -p no:cacheprovider {' '.join(folders)}"
            code, output = self._exec(unit.path, command, TEST_SECONDS, {"PYTHONPATH": self.copy, **env})
            self._record_tests(f"Pruebas de {name}", command, code, output, r"(\d+) passed")
        for app in unit.apps[:MAX_APPS]:
            self._app(unit, app, env)

    def _record_tests(self, name: str, command: str, code: int | None, output: str, passed: str) -> None:
        last = next((line for line in reversed(output.splitlines()) if line.strip()), "")
        if code == 0 and not re.search(passed, output):
            self.report.add(name, "skip", "No se ejecutó ninguna prueba de verdad: " + last, command)
        elif code == 0:
            self.report.add(name, "ok", last, command)
        else:
            self._record(name, command, code, output)

    def _migrations(self, unit: Unit, env: dict[str, str], stacks: list[Stack]) -> None:
        if not (unit.path / "alembic.ini").is_file():
            return
        name, command = f"Migraciones de {self._name(unit.path)}", f"{unit.prefix}alembic upgrade head"
        env = {"PYTHONPATH": self.copy, **env}
        # Si la URL está en `alembic.ini` con el nombre del servicio de Compose, se apunta al puerto publicado.
        for old, new in self._addresses():
            pattern = re.escape(old).replace("#", "\\#")
            self._exec(unit.path, f"sed -i -E 's#([/@]){pattern}([:/?]|$)#\\1{new}\\2#g' alembic.ini", 20)
        code, output = self._exec(unit.path, command, 120, env)
        if code == 0:
            # Un `env.py` que se traga los errores también termina con código 0.
            check = f"{unit.prefix}alembic current"
            code, output = self._exec(unit.path, check, 60, env)
            if code == 0 and "(head)" not in output:
                code, output = 1, "`alembic upgrade head` terminó sin error, pero NO aplicó las migraciones:\n" + output
        if code not in (0, None) and re.search(r"name resolution|Name or service not known|getaddrinfo", output):
            self.report.add(name, "skip", "apunta a un servidor que aquí no existe\n" + output, command)
            return
        self._record(name, command, code, output)

    def _app(self, unit: Unit, app: tuple[Path, str, str], env: dict[str, str]) -> None:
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
        external = _BACKEND.search(log) and not self.ports
        detail = "necesita un servicio externo que no está en marcha\n" if external else "No llegó a arrancar.\n"
        self.report.add(name, "skip" if external else "fail", detail + log, command)

    def _serve(self, cwd: Path, command: str, env: dict[str, str]) -> tuple[bool, list[str], str]:
        exports = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
        base = f"http://127.0.0.1:{self.port}"
        problems: list[str] = []
        with tempfile.TemporaryFile() as log:
            server = self.machine.start_server(f"cd {self._in_copy(cwd)} && exec env {exports} {command}", log)
            ready = False
            try:
                limit = time.monotonic() + START_SECONDS
                while time.monotonic() < limit and server.poll() is None:
                    self._checkpoint()
                    if self.machine.fetch(base + "/", timeout=2)[0] is not None:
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

    def _probe(self, base: str) -> list[str]:
        """Pide las rutas GET sin parámetros: ninguna debe dar un error interno."""
        paths = ["/", "/health"]
        fetch = self.machine.fetch
        # `fetch` recorta el cuerpo: el esquema se resume en la máquina.
        script = (
            "import json,sys,urllib.request as u\n"
            "s=json.load(u.build_opener(u.ProxyHandler({})).open(sys.argv[1]+'/openapi.json',timeout=10))\n"
            "print(json.dumps([p for p,m in s.get('paths',{}).items() if 'get' in m and '{' not in p and not "
            "any(a.get('required') for a in m['get'].get('parameters',[]))]))"
        )
        problems = []
        code, _ = fetch(base + "/openapi.json", timeout=10)
        if code == 200:
            result = self.machine.run(f"python3 -c {shlex.quote(script)} {base}", timeout=30)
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

    # ------------------------------------------------------------------------- entorno
    def _addresses(self) -> list[tuple[str, str]]:
        """(servicio:puerto, 127.0.0.1:puerto publicado) de los servicios del Compose en marcha."""
        pairs = []
        for service, ports in self.ports.items():
            for target, published in ports.items():
                pairs.append((f"{service}:{target}", f"127.0.0.1:{published}"))
        return sorted(pairs, key=lambda pair: -len(pair[0]))

    def _environment(self, unit: Unit, stacks: list[Stack]) -> dict[str, str]:
        """Variables del servicio en Compose (o de ``.env.example``), apuntando a los puertos publicados."""
        env = example_env(self.root) | example_env(unit.path)
        for stack in stacks:
            for service in stack.services.values():
                if unit.path in {service.context, service.dockerfile.parent if service.dockerfile else None}:
                    env |= service.env
        for old, new in self._addresses():
            host = old.split(":")[0]
            pattern = re.compile(rf"(?<=[/@]){re.escape(old)}(?=[/?]|$)")
            # `DB_HOST=postgres` suelto (no `POSTGRES_USER=postgres`, que es otra cosa).
            env = {
                k: "127.0.0.1" if v == host and re.search(r"HOST|SERVER|ADDR", k) else pattern.sub(new, v)
                for k, v in env.items()
            }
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
        if self.machine.run(f"command -v {tool}", timeout=20).returncode != 0:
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


def verify(machine: Machine, config: FactorieConfig, should_stop: Callable[[], bool] = lambda: False) -> Report:
    """Verifica el proyecto en su máquina. Dos verificaciones del mismo proyecto no se pisan: la segunda espera."""
    digest = hashlib.sha1(str(Path(machine.workdir).resolve()).encode()).hexdigest()[:12]
    with open(Path(tempfile.gettempdir()) / f"factorie-verify-{digest}.lock", "w") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if should_stop():
                    report = Report()
                    report.add("Verificación automática", "skip", "detenida mientras esperaba a otra verificación")
                    return report
                time.sleep(1)
        return Verifier(machine, config.terminal, should_stop).run()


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
