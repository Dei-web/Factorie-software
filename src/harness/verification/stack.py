"""Construye y levanta de verdad el Docker Compose del proyecto, en el host (solo en modo ``local``).

Se usa una copia del proyecto y una configuración propia: otro nombre de proyecto, volúmenes y redes
nuevos, sin ``container_name`` y con puertos libres solo en 127.0.0.1. Así no choca con lo que el usuario
tenga en marcha, y al limpiar (``down -v``) no se borra ningún dato suyo.
"""

import json
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from harness.tools.workdir_sandbox import clean_env
from harness.verification.files import walk
from harness.verification.report import Report

BUILD_SECONDS = 20 * 60
SETTLE_SECONDS = 90
STABLE_SECONDS = 12
_IGNORE = shutil.ignore_patterns(".venv", "venv", "node_modules", ".git", "__pycache__", "target")


def isolate(config: dict, project: str) -> str:
    """Adapta la salida de ``docker compose config``. Devuelve el motivo si no se puede aislar."""
    for kind in ("volumes", "networks"):
        for key, value in (config.get(kind) or {}).items():
            if (value or {}).get("external"):
                return f"usa {kind} externos ({key}), que pertenecen a otro proyecto"
            # Un `name:` o unas opciones de driver fijos podrían apuntar a datos reales.
            config[kind][key] = {"name": f"{project}_{key}"}
    config["name"] = project
    for name, service in config["services"].items():
        service.pop("container_name", None)
        ports = service.pop("ports", None) or []
        if service.get("build"):
            service.pop("image", None)  # no se pisa una imagen del usuario
            service["build"].pop("tags", None)
            service["ports"] = [
                {"target": p["target"], "host_ip": "127.0.0.1", "protocol": "tcp"}
                for p in ports if p.get("protocol", "tcp") == "tcp"
            ]
        if service.get("network_mode") == "host" or service.get("privileged"):
            return f"{name} pide la red del host o privilegios"
    return ""


def outside_mounts(config: dict, folder: Path) -> list[str]:
    return [
        f"{name}: {volume.get('source')}"
        for name, service in config["services"].items()
        for volume in service.get("volumes") or []
        if volume.get("type") == "bind" and not Path(volume["source"]).resolve().is_relative_to(folder)
    ]


def run_stack(
    root: Path, file: Path, report: Report, checkpoint: Callable[[], None], probe: Callable[[str], list[str]]
) -> None:
    label = f"Levantar {file.relative_to(root)} con Docker Compose"
    shown = "docker compose up --build"
    project = f"factorie-verify-{uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory(prefix="factorie-stack-") as temporary:
        folder = Path(temporary).resolve() / "p"
        shutil.copytree(root, folder, symlinks=True, ignore=_IGNORE)
        base = (folder / file.relative_to(root)).parent
        # Los `.env` no se suben al repositorio: lo normal es copiarlos del ejemplo.
        for example in [f for f in walk(folder) if f.name in {".env.example", ".env.sample"}]:
            if not (example.parent / ".env").exists():
                shutil.copy(example, example.parent / ".env")

        def docker(*args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["docker", "compose", *args], cwd=base, env=clean_env(), capture_output=True, text=True,
                errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
            )

        resolved = docker("-f", file.name, "config", "--format", "json")
        if resolved.returncode:
            report.add(label, "fail", resolved.stderr, "docker compose config")
            return
        config = json.loads(resolved.stdout)
        reason = isolate(config, project)
        outside = outside_mounts(config, folder)
        if outside:
            reason = "monta carpetas de fuera del proyecto: " + ", ".join(outside)
        if reason:
            report.add(label, "skip", f"No se levanta automáticamente porque {reason}.", shown)
            return
        isolated = Path(temporary) / "compose.json"
        isolated.write_text(json.dumps(config))
        compose = ("-p", project, "-f", str(isolated))
        try:
            code, output = _up(compose, base, checkpoint)
            problems = [] if code == 0 else ["No se pudo construir o arrancar." if code else "Agotó el tiempo."]
            if code == 0:
                problems = _wait(lambda: _containers(docker(*compose, "ps", "-a", "--format", "json").stdout), checkpoint)
            if code == 0 and not problems:
                problems = _probe_all(
                    _containers(docker(*compose, "ps", "-a", "--format", "json").stdout), probe, checkpoint
                )
            if problems:
                logs = docker(*compose, "logs", "--no-color", "--tail", "25").stdout if code == 0 else ""
                detail = "\n".join([*problems, "--- salida ---", (logs or output)[-6000:]])
                report.add(label, "fail", detail.replace(str(folder), str(root)), shown)
            else:
                report.add(label, "ok", f"{len(config['services'])} servicios en marcha", shown)
        finally:
            docker(*compose, "down", "-v", "--rmi", "local", "--remove-orphans", timeout=180)


def _up(compose: tuple[str, ...], cwd: Path, checkpoint: Callable[[], None]) -> tuple[int | None, str]:
    """Con sondeo y no con espera: «Detener» debe poder cortar una construcción larga."""
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(
            ["docker", "compose", *compose, "up", "-d", "--build"], cwd=cwd, env=clean_env(), stdout=log,
            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        )
        limit = time.monotonic() + BUILD_SECONDS
        try:
            while process.poll() is None and time.monotonic() < limit:
                checkpoint()
                time.sleep(1)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                code = None
            else:
                code = process.returncode
        log.seek(0)
        return code, log.read().decode("utf-8", "replace")[-8000:]


def _containers(output: str) -> list[dict]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


def _broken(container: dict) -> bool:
    state = container.get("State")
    exited = state in {"exited", "dead"} and container.get("ExitCode") != 0
    return exited or state == "restarting" or container.get("Health") == "unhealthy"


def _wait(containers: Callable[[], list[dict]], checkpoint: Callable[[], None]) -> list[str]:
    """Espera a que todo siga en pie unos segundos: un servicio roto suele caer justo después de arrancar."""
    limit, good_since = time.monotonic() + SETTLE_SECONDS, None
    while True:
        checkpoint()
        current = containers()
        broken = [c for c in current if _broken(c)]
        pending = [c for c in current if c.get("Health") == "starting" or c.get("State") == "created"]
        now = time.monotonic()
        if broken:
            return [f"{c['Service']}: {c.get('Status') or c.get('State')}" for c in broken]
        good_since = None if pending or not current else good_since or now
        if good_since and now - good_since >= STABLE_SECONDS:
            return []
        if now > limit:
            return [f"{c['Service']}: no llegó a estar listo ({c.get('Status')})" for c in pending] or ["Sin contenedores."]
        time.sleep(2)


def _probe_all(containers: list[dict], probe: Callable[[str], list[str]], checkpoint: Callable[[], None]) -> list[str]:
    problems = []
    for container in containers:
        for port in {p["PublishedPort"] for p in container.get("Publishers") or [] if p.get("PublishedPort")}:
            checkpoint()
            problems += [f"{container['Service']}: {p}" for p in probe(f"http://127.0.0.1:{port}")]
    return problems
