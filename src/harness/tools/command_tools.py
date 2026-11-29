"""Tools definidas desde el panel: un comando de terminal con parámetros ``{nombre}``.

Ejemplo: ``name="lint"``, ``command="uv run ruff check {path}"`` con el parámetro ``path``.
Los valores se escapan con ``shlex.quote`` antes de sustituirlos, y el comando corre en el
proyecto con el mismo entorno limpio que ``shell``. Pasa también por la política de terminal.
"""

import shlex
import subprocess
from pathlib import Path
from typing import Any

from strands.tools.tools import PythonAgentTool

from harness.config.agent_config import CommandTool, TerminalPolicy
from harness.policies.hooks import evaluate_command
from harness.tools.workdir_sandbox import clean_env


def render_command(template: str, values: dict[str, Any]) -> str:
    rendered = template
    for key, value in values.items():
        if isinstance(value, bool):
            value = "true" if value else "false"
        rendered = rendered.replace("{" + key + "}", shlex.quote(str(value)))
    return rendered


def make_command_tool(spec: CommandTool, workdir: Path, policy: TerminalPolicy) -> PythonAgentTool:
    properties = {p.name: {"type": p.type, "description": p.description or p.name} for p in spec.params}
    tool_spec = {
        "name": spec.name,
        "description": f"{spec.description}\n\nEjecuta: {spec.command}",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": properties,
                "required": [p.name for p in spec.params if p.required],
            }
        },
    }

    def run(tool_use, **_: Any):
        values = tool_use.get("input") or {}
        command = render_command(spec.command, values)
        action, _rule = evaluate_command(policy, command)
        if action == "deny":
            return {
                "toolUseId": tool_use["toolUseId"],
                "status": "error",
                "content": [{"text": f"Comando bloqueado por la política de terminal: {command}"}],
            }
        try:
            completed = subprocess.run(
                command,
                shell=True,
                cwd=workdir,
                env=clean_env(),
                capture_output=True,
                text=True,
                timeout=spec.timeout,
            )
        except subprocess.TimeoutExpired:
            return {
                "toolUseId": tool_use["toolUseId"],
                "status": "error",
                "content": [{"text": f"`{command}` superó {spec.timeout} s"}],
            }
        output = (completed.stdout + completed.stderr).strip()[-12000:]
        return {
            "toolUseId": tool_use["toolUseId"],
            "status": "success" if completed.returncode == 0 else "error",
            "content": [{"text": f"$ {command}\n(código {completed.returncode})\n{output}"}],
        }

    return PythonAgentTool(spec.name, tool_spec, run)
