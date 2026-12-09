"""La máquina del proyecto: el agente trabaja en el host, en la carpeta del proyecto y sin el entorno del harness."""

import asyncio
import os
import subprocess
import sys

import pytest

from harness.config.agent_config import CommandTool, FactorieConfig, HookRule, McpServer
from harness.execution.machine import LocalMachine, MachineConfig, open_machine


@pytest.fixture
def machine(tmp_path):
    return LocalMachine(tmp_path / "proyecto")


def test_commands_run_in_the_project_without_the_harness_venv(machine):
    machine.workdir.mkdir()
    result = machine.run("pwd; echo ${VIRTUAL_ENV:-sin-venv}; command -v python3", timeout=10)
    lines = result.stdout.split()
    assert lines[0] == str(machine.workdir) and lines[1] == "sin-venv"
    assert not lines[2].startswith(sys.prefix)


def test_docker_of_the_machine_is_available(machine):
    machine.workdir.mkdir()
    if subprocess.run(["docker", "version"], capture_output=True).returncode:
        pytest.skip("Docker no está en marcha")
    assert machine.run("docker ps --format '{{.Names}}'", timeout=30).returncode == 0


def test_timeout_kills_the_whole_tree(machine):
    machine.workdir.mkdir()
    with pytest.raises(subprocess.TimeoutExpired):
        machine.run("sleep 4321 & sleep 4321", timeout=1)
    assert subprocess.run(["pgrep", "-f", "^sleep 4321"], capture_output=True).stdout == b""


def test_files_through_the_sandbox(machine):
    machine.workdir.mkdir()

    async def scenario():
        sandbox = machine.sandbox
        await sandbox.write_text("rel.txt", "hola")
        assert (machine.workdir / "rel.txt").read_text() == "hola"
        (machine.workdir / "node_modules" / "x").mkdir(parents=True)
        tree = await sandbox.read_text(str(machine.workdir))
        assert "rel.txt  (4 B)" in tree and "node_modules/  (omitido)" in tree
        result = await sandbox.execute("pwd")
        assert result.stdout.strip() == str(machine.workdir)

    asyncio.run(scenario())


def test_server_check_tool(machine):
    from harness.tools.server_check import make_server_check_tool

    machine.workdir.mkdir()
    check = make_server_check_tool(machine)
    output = check(command="python3 -m http.server 18911", port=18911, paths=["/", "/nada"])
    assert "GET / -> 200" in output and "GET /nada -> 404" in output
    assert machine.fetch("http://127.0.0.1:18911/", timeout=1)[0] is None
    assert "terminó antes" in check(command="exit 3", port=18912)


def test_command_tools_and_hooks_run_in_the_project(machine):
    from harness.policies.hooks import PolicyHooks
    from harness.tools.command_tools import make_command_tool

    machine.workdir.mkdir()
    config = FactorieConfig()
    tool = make_command_tool(CommandTool(name="donde", description="d", command="pwd"), machine, config.terminal)
    text = tool._tool_func({"toolUseId": "1", "input": {}})["content"][0]["text"]
    hook = PolicyHooks(config, machine)._run(HookRule(name="h", action="run_command", command="pwd"))
    for output in (text, hook):
        assert "código 0" in output and str(machine.workdir) in output


@pytest.mark.parametrize("mode", ["single", "team"])
def test_agents_share_the_machine(machine, monkeypatch, mode):
    from strands.handlers.callback_handler import null_callback_handler
    from strands_harness.tools.subagent import AgentSpec

    from harness.agents import orchester

    machine.workdir.mkdir()
    monkeypatch.setenv("NVIDIA_API_KEY", "x")
    config = FactorieConfig()
    agent = orchester.create_orchestrator(None, machine, config=config, mode=mode, print_output=False)
    agents = [agent]
    if mode == "team":
        builder = orchester.make_specialist_builder(config, machine, [], [], [], print_output=False)
        spec = AgentSpec.__new__(AgentSpec)
        object.__setattr__(spec, "agent_type", "coding_agent")
        agents.append(builder(spec))
    for item in agents:
        assert item.sandbox is machine.sandbox
        assert item.callback_handler is null_callback_handler
        assert "docker compose up -d --build" in item.system_prompt
    assert {"shell", "server_check", "screenshot"} <= set(agents[-1].tool_names)


def test_mcp_stdio_runs_in_the_project(machine):
    from harness.mcps.configured import build_mcp_client

    machine.workdir.mkdir()
    (machine.workdir / "server.py").write_text(
        "import json, os, sys\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if 'id' not in m: continue\n"
        "    if m['method'] == 'initialize':\n"
        "        r = {'protocolVersion': m['params']['protocolVersion'], 'capabilities': {'tools': {}},"
        " 'serverInfo': {'name': 'x', 'version': '1'}}\n"
        "    else:\n"
        "        d = os.getcwd() + ' ' + os.environ.get('TOKEN', '')\n"
        "        r = {'tools': [{'name': 'donde', 'description': d, 'inputSchema': {'type': 'object'}}]}\n"
        "    print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': r}), flush=True)\n"
    )
    client = build_mcp_client(McpServer(name="m", command="python3", args=["server.py"], env={"TOKEN": "t0k"}), machine)
    with client:
        description = client.list_tools_sync()[0].tool_spec["description"]
    assert description.split() == [str(machine.workdir), "t0k"]


def test_preview_runs_on_the_machine(machine):
    from harness.execution.preview import PreviewManager

    machine.workdir.mkdir()
    (machine.workdir / "index.html").write_text("hola")

    async def scenario():
        previews = PreviewManager()
        await previews.start(machine.workdir, MachineConfig(), "python3 -m http.server 18913", 18913)
        for _ in range(50):
            if previews.describe(machine.workdir)["state"] == "ready":
                break
            await asyncio.sleep(0.2)
        info = previews.describe(machine.workdir)
        await previews.stop_all()
        return info

    info = asyncio.run(scenario())
    assert info["state"] == "ready" and info["url"] == "http://localhost:18913"
    assert machine.fetch("http://127.0.0.1:18913/", timeout=1)[0] is None


def test_unknown_machine_is_refused(tmp_path):
    assert open_machine(tmp_path).kind == "local"
    with pytest.raises(ValueError):
        open_machine(tmp_path, MachineConfig.model_construct(kind="ssh"))


def test_old_sandbox_config_is_ignored():
    config = FactorieConfig.model_validate({"sandbox": {"mode": "docker", "network": "controlled"}})
    assert config.machine.kind == "local" and "sandbox" not in config.model_dump()
