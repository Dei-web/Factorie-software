"""Arranca desde el panel la app de un proyecto en su máquina y la sigue: estado, registro y URL."""

import asyncio
import json
import re
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from harness.execution.machine import Machine, MachineConfig, ServerProcess, open_machine

_MAX_LOG = 5 * 1024 * 1024


@dataclass
class Preview:
    machine: Machine
    command: str
    port: int
    process: ServerProcess
    log: IO[bytes]
    started_at: float = field(default_factory=time.time)
    ready: bool = False
    monitor: asyncio.Task[None] | None = None

    def describe(self) -> dict[str, Any]:
        exit_code = self.process.poll()
        size = self.log.seek(0, 2)
        self.log.seek(max(0, size - 20_000))
        text = self.log.read().decode("utf-8", "replace")
        return {
            "command": self.command,
            "port": self.port,
            "state": "exited" if exit_code is not None else "ready" if self.ready else "starting",
            "exit_code": exit_code,
            "url": f"http://localhost:{self.port}",
            "started_at": self.started_at,
            "log": re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text),
        }


class PreviewManager:
    """Un servidor por proyecto, lanzado desde el panel. Todo se llama desde el bucle del servidor web."""

    def __init__(self) -> None:
        self._items: dict[Path, Preview] = {}
        self._locks: defaultdict[Path, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def start(self, workdir: Path, config: MachineConfig, command: str, port: int) -> None:
        async with self._locks[workdir]:
            await self._stop(workdir)
            machine = open_machine(workdir, config)
            # Modo «a»: permite recortar el archivo mientras el servidor sigue escribiendo al final.
            log = tempfile.TemporaryFile("a+b")
            process = await asyncio.to_thread(machine.start_server, command, log)
            preview = Preview(machine, command, port, process, log)
            preview.monitor = asyncio.create_task(self._watch(preview))
            self._items[workdir] = preview

    @staticmethod
    async def _watch(preview: Preview) -> None:
        while preview.process.poll() is None:
            if not preview.ready:
                status, _ = await asyncio.to_thread(preview.machine.fetch, f"http://localhost:{preview.port}/", 2)
                preview.ready = status is not None
            if preview.log.seek(0, 2) > _MAX_LOG:
                preview.log.truncate(0)
            await asyncio.sleep(1)

    async def _stop(self, workdir: Path) -> None:
        preview = self._items.pop(workdir, None)
        if preview is None:
            return
        if preview.monitor is not None:
            preview.monitor.cancel()
        await asyncio.to_thread(preview.process.stop)
        preview.log.close()

    async def stop(self, workdir: Path) -> None:
        async with self._locks[workdir]:
            await self._stop(workdir)

    async def stop_all(self) -> None:
        for workdir in list(self._items):
            await self.stop(workdir)

    def describe(self, workdir: Path) -> dict[str, Any] | None:
        preview = self._items.get(workdir)
        return preview.describe() if preview else None


def suggest_command(workdir: Path) -> dict[str, Any] | None:
    """Comando probable para arrancar el proyecto; el usuario puede cambiarlo."""

    def read(name: str) -> str:
        path = workdir / name
        # El proyecto no es de confianza: no se siguen enlaces hacia fuera de su carpeta.
        if not path.is_file() or not path.resolve().is_relative_to(workdir.resolve()):
            return ""
        with path.open("rb") as file:
            return file.read(200_000).decode("utf-8", "replace")

    try:
        package = json.loads(read("package.json") or "{}")
        scripts = package.get("scripts") or {}
        script = next((name for name in ("dev", "start") if name in scripts), None)
        if script:
            return {"command": f"npm install && npm run {script}", "port": 5173 if "vite" in str(scripts[script]) else 3000}
    except (ValueError, AttributeError, TypeError):
        pass
    run = "uv run"
    if not (workdir / "pyproject.toml").is_file() and (workdir / "requirements.txt").is_file():
        run = "uv run --with-requirements requirements.txt"
    for name in ("main.py", "app.py", "app/main.py", "src/main.py"):
        source = read(name)
        module = name.removesuffix(".py").replace("/", ".")
        if match := re.search(r"^(\w+)\s*(?::.*)?=\s*FastAPI\(", source, re.M):
            return {"command": f"{run} uvicorn {module}:{match[1]} --port 8000", "port": 8000}
        if re.search(r"=\s*Flask\(", source):
            return {"command": f"{run} flask --app {module} run --port 8000", "port": 8000}
    if (workdir / "index.html").is_file():
        return {"command": "python3 -m http.server 8000", "port": 8000}
    return None
