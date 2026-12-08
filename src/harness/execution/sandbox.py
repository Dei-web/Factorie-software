"""``DockerSandbox`` de Strands adaptado a Factorie: limpia los procesos que quedan vivos tras un
timeout, escribe archivos de cualquier tamaño y lista carpetas con ``read``."""

import asyncio
import shlex
import subprocess
from typing import TYPE_CHECKING, Any

from strands.sandbox.docker import DockerSandbox
from strands.sandbox.types import ExecutionResult

from harness.tools.workdir_sandbox import _SKIP_DIRS

if TYPE_CHECKING:
    from harness.execution.runtime import DockerRuntime

_MAX_ENTRIES = 300
_MAX_DEPTH = 4


class ProjectDockerSandbox(DockerSandbox):
    def __init__(self, runtime: "DockerRuntime"):
        super().__init__(runtime.container, working_dir=str(runtime.workdir))
        self._runtime = runtime

    async def execute_streaming(self, command, *, timeout=None, cwd=None, env=None, **kwargs):
        # Matar el cliente `docker exec` no mata lo que corre dentro del contenedor: si no se
        # llega al final (timeout o cancelación), se matan los procesos de esta ejecución.
        with self._runtime.tracked_exec() as execution:
            async for chunk in super().execute_streaming(
                command, timeout=timeout, cwd=cwd, env={**(env or {}), **execution.env}, **kwargs
            ):
                if isinstance(chunk, ExecutionResult):
                    execution.finished = True
                yield chunk

    async def write_file(self, path: str, content: bytes, **kwargs: Any) -> None:
        # Por stdin: la versión base manda el contenido como argumento y Linux lo limita a 128 KB.
        script = 'mkdir -p -- "$(dirname -- "$1")" && cat > "$1"'
        result = await asyncio.to_thread(
            subprocess.run,
            ["docker", "exec", "-i", "-w", self.working_dir, self.container, "sh", "-c", script, "sh", path],
            input=content,
            capture_output=True,
            timeout=60,
        )
        if result.returncode != 0:
            raise OSError(result.stderr.decode("utf-8", "replace") or f"No se pudo escribir {path}")

    async def read_text(self, path: str, encoding: str = "utf-8", **kwargs: Any) -> str:
        # `read` sobre una carpeta devuelve su árbol. Se lista dentro del contenedor: hacerlo
        # desde el host seguiría enlaces simbólicos hacia fuera del proyecto.
        if (await self.execute(f"test -d {shlex.quote(path)}")).exit_code == 0:
            return await self._tree(path)
        return await super().read_text(path, encoding=encoding, **kwargs)

    async def _tree(self, path: str) -> str:
        skip = " -o ".join(f"-name {shlex.quote(name)}" for name in sorted(_SKIP_DIRS))
        result = await self.execute(
            f"cd {shlex.quote(path)} && find . -mindepth 1 -maxdepth {_MAX_DEPTH} "
            f"\\( -type d \\( {skip} \\) -prune -printf '%P/  (omitido)\\n' \\) "
            "-o -type d -printf '%P/\\n' -o -printf '%P  (%s B)\\n' "
            f"| LC_ALL=C sort | head -n {_MAX_ENTRIES + 1}",
            timeout=30,
        )
        entries = result.stdout.splitlines()
        lines = [f"[Directorio {path}]", *entries[:_MAX_ENTRIES]]
        if not entries:
            lines.append("(vacío: el proyecto aún no tiene archivos)")
        elif len(entries) > _MAX_ENTRIES:
            lines.append(f"[… listado recortado a {_MAX_ENTRIES} entradas]")
        return "\n".join(lines)
