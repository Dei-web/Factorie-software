"""Clientes MCP a partir de la configuración del panel (stdio, HTTP streamable o SSE)."""

import os
import re

from mcp import StdioServerParameters, stdio_client
from strands.tools.mcp import MCPClient

from harness.config.agent_config import McpServer, load_config
from harness.execution.runtime import DockerRuntime, Runtime, one_shot_command


def _prefix(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


# Dentro del contenedor, `npx`/`uvx` descargan el servidor la primera vez.
_CONTAINER_STARTUP_TIMEOUT = 120


def _stdio_client(server: McpServer, command: list[str] | None) -> MCPClient:
    """``command``: envoltorio de Docker ya construido, o None para ejecutarlo en el host."""
    program, *args = command or [os.path.expanduser(server.command), *server.args]
    params = StdioServerParameters(
        command=program,
        args=args,
        env={**os.environ, **server.env} if server.env or command else None,
    )
    return MCPClient(
        lambda: stdio_client(params),
        prefix=_prefix(server.name),
        startup_timeout=_CONTAINER_STARTUP_TIMEOUT if command else 30,
        # Si un servidor no arranca, el agente sigue funcionando sin sus tools.
        continue_on_error=True,
    )


def build_mcp_client(server: McpServer, runtime: Runtime | None = None) -> MCPClient:
    """Sin ``runtime`` (botón «Probar») un servidor stdio aislado corre en un contenedor temporal."""
    if server.transport == "stdio":
        if not server.command:
            raise ValueError(f"MCP '{server.name}': falta el comando")
        inner = [server.command, *server.args]
        policy = load_config().sandbox
        if server.location == "host" or (runtime.mode if runtime else policy.mode) == "local":
            return _stdio_client(server, None)
        if isinstance(runtime, DockerRuntime):
            return _stdio_client(server, runtime.service_command(inner, server.env))
        return _stdio_client(server, one_shot_command(policy, inner, server.env))
    if server.transport == "sse":
        from mcp.client.sse import sse_client

        if not server.url:
            raise ValueError(f"MCP '{server.name}': falta la URL")
        url, headers = server.url, server.headers or None
        transport = lambda: sse_client(url=url, headers=headers)  # noqa: E731
    else:
        if not server.url:
            raise ValueError(f"MCP '{server.name}': falta la URL")
        return MCPClient(
            url=server.url,
            headers=server.headers or None,
            prefix=_prefix(server.name),
            continue_on_error=True,
        )

    return MCPClient(
        transport,
        prefix=_prefix(server.name),
        # Si un servidor no arranca, el agente sigue funcionando sin sus tools.
        continue_on_error=True,
    )


def list_server_tools(server: McpServer) -> list[dict]:
    """Conecta, lista las tools y desconecta (para el botón «Probar» del panel)."""
    client = build_mcp_client(server)
    with client:
        tools = client.list_tools_sync()
    return [{"name": t.tool_name, "description": (t.tool_spec.get("description") or "")[:300]} for t in tools]
