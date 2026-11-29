from pathlib import Path

from strands.vended_tools.handoff_to_user import handoff_to_user
from strands_harness import create_harness

from harness.config.agent_config import FactorieConfig, load_config
from harness.config.models import build_model
from harness.mcps.configured import build_mcp_client
from harness.policies.hooks import PolicyHooks
from harness.prompts.prompt_agent import AGENT_INSTRUCTIONS
from harness.tools.command_tools import make_command_tool
from harness.tools.screenshot import make_screenshot_tool
from harness.tools.server_check import make_server_check_tool
from harness.tools.workdir_sandbox import WorkdirSandbox, clean_env


def build_instructions(config: FactorieConfig) -> str:
    """Prompt del orquestador (el del panel o el por defecto) más las reglas activas."""
    instructions = config.orchestrator.instructions or AGENT_INSTRUCTIONS
    rules = [r.text.strip() for r in config.rules if r.enabled and r.text.strip()]
    if rules:
        instructions += "\n\n# Reglas del usuario (obligatorias)\n" + "\n".join(f"- {r}" for r in rules)
    return instructions


def create_orchestrator(session_manager, workdir: Path, storage=None, hooks=None, config=None):
    config = config or load_config()
    flags = config.orchestrator.tools

    builtin_tools: dict = {
        "*": False,
        "shell": flags.shell,
        "read": flags.read,
        "write": flags.write,
        "edit": flags.edit,
        "web_fetch": flags.web_fetch,
        "subagent": {"max_depth": flags.subagent_max_depth} if flags.subagent else False,
    }

    tools: list = []
    if flags.handoff_to_user:
        tools.append(handoff_to_user)
    if flags.screenshot:
        tools.append(make_screenshot_tool(workdir))
    if flags.server_check:
        tools.append(make_server_check_tool(workdir))
    tools += [
        make_command_tool(spec, workdir, config.terminal) for spec in config.command_tools if spec.enabled
    ]
    tools += [build_mcp_client(server) for server in config.mcp_servers if server.enabled]

    return create_harness(
        name="factorie_agent",
        model=build_model(config.model),
        instructions=build_instructions(config),
        builtin_tools=builtin_tools,
        tools=tools,
        session=session_manager,
        storage=storage,
        sandbox=WorkdirSandbox(workdir),
        # Se reenvían también a los subagentes: el panel ve todo el flujo y las
        # políticas de terminal/hooks les aplican igual.
        hooks=[*(hooks or []), PolicyHooks(config, workdir, run_env=clean_env())],
        # Memoria/skills del harness apagadas: evitan llamadas extra al modelo gratuito
        # y no cargan skills de herramientas que no están instaladas.
        memory=False,
        skills=False,
    )
