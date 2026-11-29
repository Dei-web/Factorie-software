"""Permisos de terminal y hooks configurables desde el panel.

- Terminal: cada comando de ``shell`` se compara con las reglas (glob sobre el comando
  completo, la primera que coincide gana). ``deny`` lo bloquea, ``ask`` pausa la ejecución
  y pide aprobación al usuario (interrupt), ``allow`` lo deja pasar.
- Hooks: reglas antes/después de cualquier tool (bloquear, pedir aprobación, ejecutar un
  comando y añadir su salida al resultado, o añadir una nota para el agente).

Se reenvía a los subagentes igual que el tracer, así que las políticas también les aplican.
"""

import fnmatch
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from strands.hooks import AfterToolCallEvent, BeforeToolCallEvent, HookProvider, HookRegistry

from harness.config.agent_config import FactorieConfig, HookRule, ShellRule, TerminalPolicy

APPROVAL_INTERRUPT = "factorie_approval"
_APPROVE = {"approve", "approved", "aprobar", "aprobado", "si", "sí", "s", "y", "yes", "ok"}


def is_approved(response: Any) -> bool:
    if isinstance(response, dict):
        return bool(response.get("approved"))
    return str(response).strip().lower() in _APPROVE


def evaluate_command(policy: TerminalPolicy, command: str) -> tuple[str, ShellRule | None]:
    """Acción para un comando de terminal: la de la primera regla que coincide, o la por defecto."""
    normalized = " ".join(command.split())
    for rule in policy.rules:
        pattern = rule.pattern.strip()
        if pattern and fnmatch.fnmatchcase(normalized, pattern):
            return rule.action, rule
    return policy.default_action, None


def _hook_matches(hook: HookRule, tool_name: str, tool_input: Any) -> bool:
    if not hook.enabled or not fnmatch.fnmatchcase(tool_name, hook.tool or "*"):
        return False
    if hook.match:
        try:
            return re.search(hook.match, json.dumps(tool_input, ensure_ascii=False)) is not None
        except re.error:
            return False
    return True


class PolicyHooks(HookProvider):
    def __init__(self, config: FactorieConfig, workdir: Path, run_env: dict[str, str] | None = None):
        self.config = config
        self.workdir = Path(workdir)
        self.run_env = run_env

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeToolCallEvent, self._before_tool)
        registry.add_callback(AfterToolCallEvent, self._after_tool)

    # ------------------------------------------------------------------ antes
    def _command_for(self, name: str, tool_input: Any) -> str | None:
        """Comando de terminal que ejecutará la tool (shell o una tool de comando), si aplica."""
        if not isinstance(tool_input, dict):
            return None
        if name == "shell":
            return str(tool_input.get("command", ""))
        for spec in self.config.command_tools:
            if spec.enabled and spec.name == name:
                from harness.tools.command_tools import render_command

                return render_command(spec.command, tool_input)
        return None

    def _ask(self, event: BeforeToolCallEvent, key: str, reason: dict) -> bool:
        response = event.interrupt(f"{APPROVAL_INTERRUPT}:{key}", reason={"type": "approval", **reason})
        return is_approved(response)

    def _before_tool(self, event: BeforeToolCallEvent) -> None:
        tool_use = event.tool_use
        name = tool_use.get("name", "")
        tool_input = tool_use.get("input") or {}

        command = self._command_for(name, tool_input)
        if command is not None:
            action, rule = evaluate_command(self.config.terminal, command)
            note = f" ({rule.note})" if rule and rule.note else ""
            if action == "deny":
                event.cancel_tool = (
                    f"Comando bloqueado por la política de terminal{note}: `{command}`. "
                    "No lo intentes de nuevo; busca otra forma o pide permiso con handoff_to_user."
                )
                return
            if action == "ask":
                approved = self._ask(
                    event,
                    "shell",
                    {
                        "tool": name,
                        "command": command,
                        "rule": rule.pattern if rule else "(por defecto)",
                        "message": f"El agente quiere ejecutar un comando{note}",
                    },
                )
                if not approved:
                    event.cancel_tool = f"El usuario rechazó el comando `{command}`."
                    return

        for index, hook in enumerate(self.config.hooks):
            if hook.event != "before_tool" or not _hook_matches(hook, name, tool_input):
                continue
            if hook.action == "block":
                event.cancel_tool = hook.message or f"Bloqueado por el hook '{hook.name}'."
                return
            if hook.action == "ask":
                approved = self._ask(
                    event,
                    f"hook{index}",
                    {
                        "tool": name,
                        "input": tool_input,
                        "rule": hook.name,
                        "message": hook.message or f"El hook '{hook.name}' pide aprobación para {name}",
                    },
                )
                if not approved:
                    event.cancel_tool = f"El usuario rechazó {name} (hook '{hook.name}')."
                    return

    # ---------------------------------------------------------------- después
    def _after_tool(self, event: AfterToolCallEvent) -> None:
        tool_use = event.tool_use
        name = tool_use.get("name", "")
        tool_input = tool_use.get("input") or {}
        result = event.result or {}
        failed = result.get("status") == "error" or event.exception is not None
        extra: list[str] = []

        for hook in self.config.hooks:
            if hook.event != "after_tool" or not _hook_matches(hook, name, tool_input):
                continue
            if hook.only_on_error and not failed:
                continue
            if hook.action == "note" and hook.message:
                extra.append(f"[hook {hook.name}] {hook.message}")
            elif hook.action == "run_command" and hook.command:
                extra.append(self._run(hook))

        if extra:
            content = list(result.get("content") or [])
            content.append({"text": "\n\n".join(extra)})
            event.result = {**result, "content": content}

    def _run(self, hook: HookRule) -> str:
        try:
            completed = subprocess.run(
                hook.command,
                shell=True,
                cwd=self.workdir,
                env=self.run_env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            output = (completed.stdout + completed.stderr).strip()
            if len(output) > 6000:
                output = output[:6000] + "\n… (salida recortada)"
            return f"[hook {hook.name}] $ {hook.command}  (código {completed.returncode})\n{output}"
        except subprocess.TimeoutExpired:
            return f"[hook {hook.name}] $ {hook.command}: superó 120 s"
        except Exception as error:
            return f"[hook {hook.name}] error al ejecutar `{hook.command}`: {error}"
