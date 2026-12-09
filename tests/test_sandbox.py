"""Aislamiento real: crea contenedores Docker sobre carpetas temporales."""

import asyncio
import os
import shutil
import subprocess
import time

import pytest

from harness.config.agent_config import CommandTool, FactorieConfig, HookRule, McpServer
from harness.execution import runtime as rt
from harness.execution.policy import RuntimePolicy

if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode:
    pytest.skip("Docker no está disponible", allow_module_level=True)


@pytest.fixture(scope="module")
def make(tmp_path_factory):
    root = tmp_path_factory.mktemp("projects")
    patch = pytest.MonkeyPatch()
    patch.setattr(rt, "GENERATED_PROJECTS_DIR", root)
    patch.setenv("SECRET_API_KEY", "no-debe-verse")
    created = []

    def factory(name, **policy):
        runtime = rt.create_runtime(root / name, RuntimePolicy(**policy))
        created.append(runtime)
        return runtime

    yield factory
    for runtime in created:
        subprocess.run(["docker", "rm", "-f", runtime.container], capture_output=True)
    rt._runtimes.clear()
    rt.stop_all()
    patch.undo()


@pytest.fixture(scope="module")
def project(make):
    return make("uno")


def sh(runtime, command, timeout=30):
    return runtime.run(command, timeout=timeout)


def test_toolchain_and_file_ownership(project):
    result = sh(project, "python3 -V && uv -V && node -v && npm -v && git --version && pwd && touch f")
    assert result.returncode == 0, result.stderr
    assert str(project.workdir) in result.stdout
    assert (project.workdir / "f").stat().st_uid == os.getuid()


def test_host_is_not_visible(project):
    assert sh(project, f"ls {os.path.expanduser('~')}").returncode != 0
    assert sh(project, "ls /var/run/docker.sock").returncode != 0
    assert "no-debe-verse" not in sh(project, "env; cat /proc/*/environ").stdout
    assert sh(project, "id -u").stdout.strip() == str(os.getuid())
    status = sh(project, "cat /proc/self/status").stdout
    assert "CapEff:\t0000000000000000" in status and "NoNewPrivs:\t1" in status


@pytest.mark.parametrize("network", ["controlled", "open"])
def test_projects_are_isolated_from_each_other(make, network):
    project, other = make(f"uno-{network}", network=network), make(f"dos-{network}", network=network)
    assert other.container != project.container
    (other.workdir / "privado").write_text("x")
    assert sh(project, f"cat {other.workdir}/privado").returncode != 0
    ip = sh(other, "hostname -i").stdout.strip()
    server = other.start_server("python3 -m http.server 8000", subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 10
        while other.fetch("http://127.0.0.1:8000/")[0] != 200 and time.monotonic() < deadline:
            time.sleep(0.2)
        if network == "open":
            assert other.fetch(f"http://{ip}:8000/")[0] == 200
        assert project.fetch(f"http://{ip}:8000/", timeout=2)[0] is None
    finally:
        server.stop()


def test_harness_database_is_unreachable(make):
    project = make("uno-open", network="open")
    gateway = subprocess.run(
        ["docker", "network", "inspect", "-f", "{{(index .IPAM.Config 0).Gateway}}", rt.NETWORK],
        capture_output=True, text=True,
    ).stdout.strip()
    code = "import socket,sys; socket.create_connection((sys.argv[1], 5437), 2)"
    for host in ("127.0.0.1", gateway):
        assert sh(project, f'python3 -c "{code}" {host}').returncode != 0


def test_files_through_the_sandbox(project):
    async def scenario():
        sandbox = project.sandbox
        big = bytes(range(256)) * 4000  # ~1 MB binario
        path = f"{project.workdir}/a b/ñ'.bin"
        await sandbox.write_file(path, big)
        assert await sandbox.read_file(path) == big
        await sandbox.write_text("rel.txt", "hola")
        assert await sandbox.read_text(f"{project.workdir}/rel.txt") == "hola"
        os.symlink(os.path.expanduser("~"), project.workdir / "escape")
        (project.workdir / "node_modules" / "x").mkdir(parents=True)
        tree = await sandbox.read_text(str(project.workdir))
        assert "rel.txt  (4 B)" in tree and "node_modules/  (omitido)" in tree
        assert "node_modules/x" not in tree and "escape/" not in tree
        with pytest.raises(FileNotFoundError):
            await sandbox.read_text(f"{project.workdir}/escape/.bashrc")

    asyncio.run(scenario())


def test_timeout_kills_processes_inside(project):
    command = "setsid sleep 4321 & sleep 4321"
    with pytest.raises(TimeoutError):
        asyncio.run(project.sandbox.execute(command, timeout=1))
    assert sh(project, "pgrep -f '^sleep 4321'").stdout == ""
    with pytest.raises(subprocess.TimeoutExpired):
        sh(project, command, timeout=1)
    assert sh(project, "pgrep -f '^sleep 4321'").stdout == ""


def test_cancellation_kills_processes_inside(project):
    async def scenario():
        task = asyncio.create_task(project.sandbox.execute("sleep 4322"))
        await asyncio.sleep(1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert sh(project, "pgrep -f '^sleep 4322'").stdout == ""


def test_server_check_tool(project):
    from harness.tools.server_check import make_server_check_tool

    check = make_server_check_tool(project)
    output = check(command="python3 -m http.server 8011", port=8011, paths=["/", "/nada"])
    assert "GET / -> 200" in output and "GET /nada -> 404" in output
    assert project.fetch("http://127.0.0.1:8011/", timeout=1)[0] is None
    assert "terminó antes" in check(command="exit 3", port=8012)


def test_command_tools_and_hooks_run_inside(project):
    from harness.policies.hooks import PolicyHooks
    from harness.tools.command_tools import make_command_tool

    config = FactorieConfig()
    host = os.uname().nodename
    spec = CommandTool(name="donde", description="d", command="uname -n")
    tool = make_command_tool(spec, project, config.terminal)
    text = tool._tool_func({"toolUseId": "1", "input": {}})["content"][0]["text"]
    hook = PolicyHooks(config, project)._run(HookRule(name="h", action="run_command", command="uname -n"))
    for output in (text, hook):
        assert "código 0" in output and host not in output


def test_stop_and_recover(project):
    sh(project, "echo persistente > dato && echo cache > ~/cache")
    project.stop()
    state = ["docker", "inspect", "-f", "{{.State.Running}}", project.container]
    assert subprocess.run(state, capture_output=True, text=True).stdout.strip() == "false"
    project.ensure()
    assert sh(project, "cat dato ~/cache").stdout.split() == ["persistente", "cache"]
    subprocess.run(["docker", "rm", "-f", project.container], capture_output=True, check=True)
    project.ensure()
    assert sh(project, "cat dato").stdout.strip() == "persistente"


def test_policy_change_recreates_container(make):
    make("tres")
    runtime = make("tres", network="none", memory="256m", env_passthrough=["SECRET_API_KEY"])
    assert sh(runtime, "echo $SECRET_API_KEY").stdout.strip() == "no-debe-verse"
    assert sh(runtime, "cat /sys/fs/cgroup/memory.max").stdout.strip() == str(256 * 1024**2)
    assert runtime.fetch("http://1.1.1.1/", timeout=2)[0] is None


def test_only_generated_projects_can_be_mounted(project, tmp_path):
    with pytest.raises(RuntimeError, match="Solo se pueden montar"):
        rt.DockerRuntime(tmp_path, RuntimePolicy())


def test_docker_failure_never_falls_back_to_local(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "unix:///no/existe.sock")
    with pytest.raises(RuntimeError, match="docker"):
        rt.check_backend(RuntimePolicy())


@pytest.mark.parametrize("mode", ["single", "team"])
def test_agents_share_the_sandbox(project, monkeypatch, mode):
    from strands.handlers.callback_handler import null_callback_handler
    from strands_harness.tools.subagent import AgentSpec

    from harness.agents import orchester

    monkeypatch.setenv("NVIDIA_API_KEY", "x")
    config = FactorieConfig()
    agent = orchester.create_orchestrator(None, project, config=config, mode=mode, print_output=False)
    agents = [agent]
    if mode == "team":
        builder = orchester.make_specialist_builder(config, project, [], [], [], print_output=False)
        spec = AgentSpec.__new__(AgentSpec)
        object.__setattr__(spec, "agent_type", "coding_agent")
        agents.append(builder(spec))
    for item in agents:
        assert item.sandbox is project.sandbox
        assert item.callback_handler is null_callback_handler
    assert {"shell", "server_check", "screenshot"} <= set(agents[-1].tool_names)


# --------------------------------------------------------------------- red controlada
def test_controlled_network_only_reaches_allowed_domains(project):
    assert sh(project, "ls /sys/class/net").stdout.split() == ["lo"]
    assert sh(project, "curl -sSf -m 20 -o /dev/null https://pypi.org/simple/pip/").returncode == 0
    for url in ("https://example.com", "http://pypi.org", "https://pypi.org:8443", "https://1.1.1.1"):
        denied = sh(project, f"curl -sSf -m 20 -o /dev/null {url}")
        assert denied.returncode != 0 and "403" in denied.stderr, url
    assert sh(project, "curl -sS -m 5 --noproxy '*' https://pypi.org").returncode != 0
    assert sh(project, "touch /run/factorie/x; rm -f /run/factorie/proxy.sock").returncode != 0


def test_package_managers_work_through_the_proxy(project):
    commands = (
        "uv venv -q --clear v && uv pip install -q --python v/bin/python idna && v/bin/python -c 'import idna'",
        "mkdir -p n && cd n && npm init -y >/dev/null && npm install --silent is-odd && node -e 'require(\"is-odd\")'",
        "node -e 'fetch(\"https://registry.npmjs.org/is-odd\").then(r => process.exit(r.ok ? 0 : 1))'",
        "git ls-remote https://github.com/octocat/Hello-World HEAD",
    )
    for command in commands:
        result = sh(project, command, timeout=120)
        assert result.returncode == 0, (command, result.stderr)


def test_screenshot_inside_the_container(project, tmp_path):
    from harness.tools.screenshot import make_screenshot_tool

    (project.workdir / "pagina ñ.html").write_text(
        "<body style='background:red'><script>console.log('desde-la-pagina')</script>"
    )
    shot = make_screenshot_tool(project)
    result = shot(target="pagina ñ.html", width=400, height=300)
    assert result["status"] == "success", result
    assert result["content"][1]["image"]["source"]["bytes"].startswith(b"\x89PNG")
    assert "desde-la-pagina" in result["content"][0]["text"]
    secret = tmp_path / "host.html"
    secret.write_text("privado")
    assert shot(target=str(secret))["status"] == "error"


def test_mcp_stdio_runs_inside_and_stops_with_the_container(make):
    from harness.mcps.configured import build_mcp_client

    runtime = make("mcp")
    (runtime.workdir / "server.py").write_text(
        "import json, os, sys\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if 'id' not in m: continue\n"
        "    if m['method'] == 'initialize':\n"
        "        r = {'protocolVersion': m['params']['protocolVersion'], 'capabilities': {'tools': {}},"
        " 'serverInfo': {'name': 'x', 'version': '1'}}\n"
        "    else:\n"
        "        d = os.uname().nodename + ' ' + os.environ.get('TOKEN', '') + ' ' + os.environ.get('SECRET_API_KEY', '-')\n"
        "        r = {'tools': [{'name': 'donde', 'description': d, 'inputSchema': {'type': 'object'}}]}\n"
        "    print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': r}), flush=True)\n"
    )
    server = McpServer(name="m", command="python3", args=["server.py"], env={"TOKEN": "t0k"})
    client = build_mcp_client(server, runtime)
    with client:
        description = client.list_tools_sync()[0].tool_spec["description"]
        hostname = sh(runtime, "uname -n").stdout.strip()
        assert description.split() == [hostname, "t0k", "-"]
        runtime.stop()
        state = ["docker", "inspect", "-f", "{{.State.Running}}", runtime.container]
        assert subprocess.run(state, capture_output=True, text=True).stdout.strip() == "false"


def test_preview_bridge(project):
    import urllib.request

    from harness.execution.preview import start_bridge

    (project.workdir / "hola.txt").write_text("hola" * 50_000)

    async def scenario():
        server = await start_bridge(project, 8020)
        url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/hola.txt"
        bodies = await asyncio.gather(
            *(asyncio.to_thread(lambda: urllib.request.urlopen(url, timeout=20).read()) for _ in range(5))
        )
        server.close()
        return bodies

    process = project.start_server("python3 -m http.server 8020 --bind 127.0.0.1", subprocess.DEVNULL)
    try:
        while project.fetch("http://127.0.0.1:8020/")[0] != 200:
            time.sleep(0.2)
        assert all(body == b"hola" * 50_000 for body in asyncio.run(scenario()))
    finally:
        process.stop()


def test_verification_uses_a_real_postgres(make):
    from harness.verification.verifier import Verifier

    project = make("verificado")
    (project.workdir / "compose.yml").write_text(
        "services:\n"
        "  db: {image: 'postgres:16', environment: {POSTGRES_USER: shop, POSTGRES_DB: tienda}}\n"
        "  cache: {image: 'redis:7'}\n"
    )
    verifier = Verifier(project)
    verifier.deadline = time.monotonic() + 120
    from harness.verification.compose import load_stacks
    from harness.verification.files import walk

    stacks = load_stacks(verifier.root, walk(verifier.root), verifier.report)
    assert verifier._start_backends(stacks, []) == {"postgres": "127.0.0.1", "redis": "127.0.0.1"}
    sql = "psql -h 127.0.0.1 -U shop tienda -Atc"
    assert sh(project, f"{sql} 'create table t(x int)'").returncode == 0
    # Cada verificación empieza con la base vacía.
    verifier._start_backends(stacks, [])
    assert sh(project, f"{sql} \"select count(*) from pg_tables where tablename='t'\"").stdout.strip() == "0"
