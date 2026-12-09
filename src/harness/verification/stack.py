"""Levanta de verdad el Docker Compose del proyecto, en su máquina y con su nombre, como lo haría el usuario.

No hay copia ni nombres cambiados: se construye y arranca el Compose real del proyecto y se deja en marcha.
Si un puerto está ocupado o una imagen no existe, es un fallo del proyecto y así se informa. Se hace en dos
momentos:

- ``start_services``: antes de las pruebas, solo los servicios de imagen (base de datos, Redis…), para que
  migraciones y pruebas los usen por su puerto publicado.
- ``run_stack``: al final, todo con ``--build``, y se comprueba que cada servicio sigue en pie y responde.
"""

import json
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from harness.tools.workdir_sandbox import clean_env
from harness.verification.compose import Stack
from harness.verification.report import Report

BUILD_SECONDS = 20 * 60
SERVICES_SECONDS = 10 * 60
SETTLE_SECONDS = 90
STABLE_SECONDS = 12
TIMEOUT_NOTE = (
    "Agotó el tiempo ({minutes} min) descargando, construyendo o arrancando. Con una conexión lenta la primera "
    "vez puede no caber: lo ya descargado y construido se conserva y la siguiente verificación sigue desde ahí. "
    "Si la salida no muestra un error, no cambies el código por esto: vuelve a verificar."
)


def _compose(file: Path, *args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "compose", "-f", file.name, *args], cwd=file.parent, env=clean_env(), capture_output=True,
        text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
    )


def containers(file: Path) -> list[dict]:
    output = _compose(file, "ps", "-a", "--format", "json").stdout
    found: list[dict] = []
    for line in output.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        found += item if isinstance(item, list) else [item]
    return found


def published(file: Path) -> dict[str, dict[int, int]]:
    """Puertos publicados de los servicios en marcha: {servicio: {puerto interno: puerto en la máquina}}."""
    ports: dict[str, dict[int, int]] = {}
    for container in containers(file):
        if container.get("State") != "running":
            continue
        for publisher in container.get("Publishers") or []:
            if publisher.get("PublishedPort"):
                ports.setdefault(container["Service"], {})[publisher["TargetPort"]] = publisher["PublishedPort"]
    return ports


def _up(file: Path, args: list[str], checkpoint: Callable[[], None], seconds: float) -> tuple[int | None, str]:
    """Con sondeo y no con espera: «Detener» debe poder cortar una construcción larga."""
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(
            ["docker", "compose", "-f", file.name, "up", "-d", *args], cwd=file.parent, env=clean_env(),
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        )
        limit = time.monotonic() + seconds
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


def _broken(container: dict) -> bool:
    state = container.get("State")
    exited = state in {"exited", "dead"} and container.get("ExitCode") != 0
    return exited or state == "restarting" or container.get("Health") == "unhealthy"


def _wait(file: Path, services: set[str] | None, checkpoint: Callable[[], None]) -> list[str]:
    """Espera a que todo siga en pie unos segundos: un servicio roto suele caer justo después de arrancar."""
    limit, good_since = time.monotonic() + SETTLE_SECONDS, None
    while True:
        checkpoint()
        current = [c for c in containers(file) if services is None or c.get("Service") in services]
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


def _failure(file: Path, code: int | None, output: str, seconds: float) -> str:
    if code is None:
        return TIMEOUT_NOTE.format(minutes=int(seconds // 60)) + "\n--- salida ---\n" + output
    hint = ""
    if "port is already allocated" in output or "address already in use" in output:
        hint = "Un puerto publicado ya lo usa otro programa de la máquina: cambia el de este proyecto en `.env`.\n"
    return hint + "No se pudo construir o arrancar.\n--- salida ---\n" + output


def start_services(root: Path, stack: Stack, report: Report, checkpoint: Callable[[], None]) -> dict[str, dict[int, int]]:
    """Arranca los servicios de imagen (sin ``build``) para que las pruebas los usen. Devuelve sus puertos."""
    names = sorted(name for name, service in stack.services.items() if service.image and service.context is None)
    if not names:
        return {}
    label = f"Servicios de {stack.file.relative_to(root)} ({', '.join(names)})"
    shown = "docker compose up -d " + " ".join(names)
    code, output = _up(stack.file, names, checkpoint, SERVICES_SECONDS)
    if code != 0:
        report.add(label, "fail" if code else "skip", _failure(stack.file, code, output, SERVICES_SECONDS), shown)
        return {}
    problems = _wait(stack.file, set(names), checkpoint)
    if problems:
        logs = _compose(stack.file, "logs", "--no-color", "--tail", "25", *names).stdout
        report.add(label, "fail", "\n".join([*problems, "--- logs ---", logs[-5000:]]), shown)
        return {}
    ports = published(stack.file)
    report.add(label, "ok", "en marcha: " + ", ".join(
        f"{name} en {', '.join(f'127.0.0.1:{p}' for p in ports[name].values())}" if name in ports
        else f"{name} (sin puerto publicado)" for name in names
    ), shown)
    return ports


def run_stack(
    root: Path, file: Path, report: Report, checkpoint: Callable[[], None], probe: Callable[[str], list[str]]
) -> None:
    """Construye y levanta todo el Compose, comprueba que sigue en pie y llama a sus puertos. Queda en marcha."""
    label = f"Levantar {file.relative_to(root)} con Docker Compose"
    shown = "docker compose up -d --build"
    code, output = _up(file, ["--build"], checkpoint, BUILD_SECONDS)
    if code != 0:
        report.add(label, "fail" if code else "skip", _failure(file, code, output, BUILD_SECONDS), shown)
        return
    problems = _wait(file, None, checkpoint)
    running = containers(file)
    if not problems:
        for container in running:
            ports = {p["PublishedPort"] for p in container.get("Publishers") or [] if p.get("PublishedPort")}
            for port in sorted(ports):
                checkpoint()
                problems += [f"{container['Service']}: {p}" for p in probe(f"http://127.0.0.1:{port}")]
    if problems:
        logs = _compose(file, "logs", "--no-color", "--tail", "25").stdout
        report.add(label, "fail", "\n".join([*problems, "--- logs ---", logs[-6000:]]), shown)
        return
    urls = sorted({
        f"{c['Service']}: http://127.0.0.1:{p['PublishedPort']}"
        for c in running for p in c.get("Publishers") or [] if p.get("PublishedPort")
    })
    report.add(label, "ok", f"{len(running)} servicios en marcha (siguen levantados)\n" + "\n".join(urls), shown)
