"""Comprobaciones de Docker Compose sin construir ni levantar nada (de eso se ocupa ``stack.py``).

Dentro del contenedor del proyecto no hay Docker, y construir en el host ejecutaría código del agente
fuera del aislamiento. Aun así se detectan los errores más comunes: imágenes que no existen, archivos
que el Dockerfile copia y no están, y comandos de arranque que apuntan a un módulo inexistente.
"""

import json
import posixpath
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from harness.verification.files import read
from harness.verification.report import Report

NAMES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
# Solo Docker Hub: el nombre lo escribe el agente y la consulta sale del host, no del contenedor.
_HUB_IMAGE = re.compile(r"[a-z0-9_-]+(?:/[a-z0-9._-]+)?(?::[A-Za-z0-9._-]{1,128})?")
_VARIABLE = re.compile(r"\$\$|\$\{(\w+)(?:(:?[-?+])([^}]*))?\}|\$(\w+)")


@dataclass
class Service:
    name: str
    image: str = ""
    context: Path | None = None
    dockerfile: Path | None = None
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class Stack:
    file: Path
    services: dict[str, Service] = field(default_factory=dict)


def parse_env(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and re.fullmatch(r"\w+", key.strip()):
            value = value.strip()
            if value[:1] in {'"', "'"}:
                value = value[1:].split(value[0], 1)[0]
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0]
            values[key.strip()] = value
    return values


def interpolate(value: str, env: dict[str, str]) -> str:
    def replace(match: re.Match) -> str:
        if match[0] == "$$":
            return "$"
        current = env.get(match[1] or match[4], "")
        operator = match[2] or ""
        return (match[3] or "") if not current and operator.endswith("-") else current

    return _VARIABLE.sub(replace, value)


def example_env(folder: Path) -> dict[str, str]:
    return next((parse_env(text) for n in (".env.example", ".env.sample", ".env") if (text := read(folder / n))), {})


def _inside(root: Path, path: Path) -> Path | None:
    resolved = path.resolve()
    return resolved if resolved.is_relative_to(root.resolve()) else None


def load_stacks(root: Path, files: list[Path], report: Report) -> list[Stack]:
    stacks = []
    for file in [f for f in files if f.name in NAMES]:
        label = str(file.relative_to(root))
        env = example_env(file.parent)
        try:
            data = yaml.safe_load(read(file)) or {}
            services = data["services"]
            assert isinstance(services, dict)
        except (yaml.YAMLError, KeyError, TypeError, AssertionError, RecursionError) as error:
            report.add(f"{label} es válido", "fail", f"No se puede interpretar: {error!r}")
            continue
        stack = Stack(file)
        for name, raw in services.items():
            if not isinstance(raw, dict):
                report.add(f"{label}: {name}", "fail", "El servicio no es un bloque válido.")
                continue
            service = Service(str(name), image=interpolate(str(raw.get("image") or ""), env))
            build = raw.get("build")
            if build:
                build = build if isinstance(build, dict) else {"context": build}
                context = file.parent / interpolate(str(build.get("context") or "."), env)
                service.context = _inside(root, context)
                if service.context is None:
                    report.add(f"{label}: {name}", "fail", f"El contexto de build está fuera del proyecto: {context}")
                else:
                    service.dockerfile = _inside(
                        root, service.context / interpolate(str(build.get("dockerfile") or "Dockerfile"), env)
                    )
            service.env = _environment(root, file.parent, raw, env)
            _check_volumes(root, file, name, raw, env, report)
            stack.services[service.name] = service
        stacks.append(stack)
    return stacks


def _environment(root: Path, folder: Path, raw: dict, env: dict[str, str]) -> dict[str, str]:
    values: dict[str, str] = {}
    env_files = raw.get("env_file") or []
    for item in env_files if isinstance(env_files, list) else [env_files]:
        path = _inside(root, folder / str(item.get("path", "") if isinstance(item, dict) else item))
        if path is not None:
            values |= parse_env(read(path)) if path.is_file() else example_env(path.parent)
    entries = raw.get("environment") or {}
    if isinstance(entries, list):
        entries = dict(str(e).partition("=")[::2] for e in entries)
    for key, value in entries.items():
        if re.fullmatch(r"\w+", str(key)):
            values[str(key)] = interpolate("" if value is None else str(value), env)
    return values


def _check_volumes(root: Path, file: Path, name: str, raw: dict, env: dict[str, str], report: Report) -> None:
    for volume in raw.get("volumes") or []:
        if isinstance(volume, dict):
            source = str(volume.get("source") or "") if volume.get("type") == "bind" else ""
        else:
            source = interpolate(str(volume), env).split(":", 1)[0]
        # Solo archivos: una carpeta que falta la crea Docker y suele ser para datos.
        if source.startswith(".") and posixpath.splitext(source)[1]:
            if not (file.parent / source).exists():
                report.add(f"{file.relative_to(root)}: {name}", "fail", f"Monta {source}, que no existe.")


# ------------------------------------------------------------------------------ imágenes
@lru_cache(maxsize=256)
def image_exists(image: str) -> bool | None:
    """True/False según Docker Hub; None si no se pudo saber."""
    try:
        result = subprocess.run(
            ["docker", "manifest", "inspect", image], capture_output=True, text=True, timeout=40
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode == 0:
        return True
    missing = ("no such manifest", "manifest unknown", "not found")
    return False if any(m in result.stderr.lower() for m in missing) else None


def check_images(root: Path, stacks: list[Stack], bases: set[str], allowed: bool, report: Report) -> None:
    images = {s.image for stack in stacks for s in stack.services.values() if s.image and s.context is None} | bases
    if not images:
        return
    missing, unknown = [], []
    for image in sorted(images)[:20]:
        exists = image_exists(image) if allowed and _HUB_IMAGE.fullmatch(image) else None
        if exists is False:
            missing.append(image)
        elif exists is None:
            unknown.append(image)
    if missing:
        report.add(
            "Imágenes de Docker", "fail",
            "Estas imágenes NO existen en Docker Hub (comprobado desde fuera del contenedor; no es un problema de "
            "red): " + ", ".join(missing) + ". Usa una etiqueta publicada, con la versión completa (p. ej. X.Y.Z).",
        )
    elif not unknown:
        report.add("Imágenes de Docker", "ok", f"{len(images)} existen en Docker Hub")
    if unknown:
        report.add("Imágenes de Docker sin comprobar", "skip", ", ".join(unknown))


# ---------------------------------------------------------------------------- Dockerfile
def _instructions(text: str) -> list[tuple[str, str]]:
    result = []
    joined = re.sub(r"\\\s*\n(?:\s*#.*\n)*", " ", text)
    for line in joined.splitlines():
        word, _, rest = line.strip().partition(" ")
        if word and not word.startswith("#"):
            result.append((word.upper(), rest.strip()))
    return result


def _exec_form(value: str) -> list[str]:
    try:
        parsed = json.loads(value)
        return [str(p) for p in parsed] if isinstance(parsed, list) else []
    except ValueError:
        try:
            return shlex.split(value)
        except ValueError:
            return []


def check_dockerfile(root: Path, service: Service, label: str, report: Report) -> set[str]:
    """Comprueba el Dockerfile de un servicio y devuelve sus imágenes base."""
    name = f"Dockerfile de {label}"
    context, dockerfile = service.context, service.dockerfile
    if context is None:
        return set()
    if dockerfile is None or not read(dockerfile):
        report.add(name, "fail", f"No existe el Dockerfile que indica Compose ({dockerfile}).")
        return set()

    bases: set[str] = set()
    stages: set[str] = set()
    problems: list[str] = []
    workdir, python_paths = "/", []
    files: dict[str, Path] = {}  # ruta en la imagen -> archivo o carpeta del contexto
    command: list[str] = []
    installs_project = False
    for word, rest in _instructions(read(dockerfile)):
        if word == "FROM":
            tokens = [t for t in rest.split() if not t.startswith("--")]
            if tokens and tokens[0] not in stages and tokens[0] != "scratch" and "$" not in tokens[0]:
                bases.add(tokens[0])
            if len(tokens) == 3 and tokens[1].upper() == "AS":
                stages.add(tokens[2])
            workdir, files, command, python_paths = "/", {}, [], []
        elif word == "WORKDIR":
            workdir = posixpath.normpath(posixpath.join(workdir, rest.strip("\"'")))
        elif word == "ENV" and (match := re.search(r"PYTHONPATH[= ]\"?([^\s\"]+)", rest)):
            python_paths = [posixpath.join(workdir, p) for p in match[1].split(":") if p and "$" not in p]
        elif word in {"COPY", "ADD"}:
            tokens = _exec_form(rest) if rest.startswith("[") else rest.split()
            if any(t.startswith("--from") for t in tokens):
                installs_project = True  # viene de otra etapa: no se puede seguir la pista
                continue
            tokens = [t for t in tokens if not t.startswith("--")]
            if len(tokens) < 2 or "<<" in rest:
                continue
            *sources, target = tokens
            for source in sources:
                if "$" in source or source.startswith(("http://", "https://")):
                    continue
                relative = posixpath.normpath(source.lstrip("/")) if source.lstrip("/") else "."
                matches = [context] if relative == "." else (
                    list(context.glob(relative)) if not relative.startswith("..") else []
                )
                if not matches:
                    problems.append(f"COPY {source}: no existe en el contexto de build ({context.relative_to(root)}/)")
                for match in matches:
                    base = posixpath.join(workdir, target)
                    into_folder = match.is_file() and (target.endswith(("/", ".")) or len(sources) > 1)
                    files[posixpath.normpath(posixpath.join(base, match.name) if into_folder else base)] = match
        elif word == "RUN" and re.search(r"(pip|uv|poetry)\b.*\b(install|sync)\b", rest):
            installs_project = installs_project or bool(re.search(r"install (?!-e).*\s\.(\s|$|\[)", rest))
        elif word in {"CMD", "ENTRYPOINT"}:
            command = command + _exec_form(rest) if word == "CMD" and command else _exec_form(rest)

    problem = _missing_module(command, workdir, python_paths, files)
    if problem and not installs_project:
        problems.append(problem)
    if problems:
        report.add(name, "fail", "\n".join(problems), command=f"docker compose build {service.name}")
    return bases


def _missing_module(command: list[str], workdir: str, python_paths: list[str], files: dict[str, Path]) -> str:
    program = next((i for i, part in enumerate(command) if part.split("/")[-1] in {"uvicorn", "gunicorn"}), None)
    if program is None or "--app-dir" in command or any("cd " in part for part in command):
        return ""
    target = next((p for p in command[program + 1:] if re.fullmatch(r"[\w.]+:\w+(\(\))?", p)), None)
    if target is None or re.fullmatch(r"[\d.]+:\d+", target):
        return ""
    module = target.split(":")[0].replace(".", "/")
    for folder in [workdir, *python_paths]:
        for candidate in (f"{folder}/{module}.py", f"{folder}/{module}/__init__.py"):
            candidate = posixpath.normpath(candidate)
            for image_path, source in files.items():
                if candidate == image_path and source.is_file():
                    return ""
                prefix = image_path.rstrip("/") + "/"
                if candidate.startswith(prefix) and (source / candidate[len(prefix):]).is_file():
                    return ""
    return (
        f"El comando arranca «{target}», pero con lo que copia el Dockerfile no existe {workdir.rstrip('/')}/{module}.py "
        "dentro de la imagen."
    )


def check_stacks(
    root: Path, files: list[Path], allowed: bool, report: Report, will_run: bool = False
) -> list[Stack]:
    stacks = load_stacks(root, files, report)
    bases: set[str] = set()
    for stack in stacks:
        before = len(report.of("fail"))
        for service in stack.services.values():
            bases |= check_dockerfile(root, service, service.name, report)
        if len(report.of("fail")) == before:
            report.add(f"{stack.file.relative_to(root)}: estructura", "ok", f"{len(stack.services)} servicios")
    check_images(root, stacks, bases, allowed, report)
    if stacks and not will_run:
        report.add(
            "Levantar el stack con Docker Compose", "skip",
            "no hay Docker dentro del contenedor: pruébalo con `docker compose up --build`",
        )
    return stacks


