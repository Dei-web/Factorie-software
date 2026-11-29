"""Clientes MCP a partir de la configuración del panel (stdio, HTTP streamable o SSE)."""

import os
import re

from mcp import StdioServerParameters, stdio_client
from strands.tools.mcp import MCPClient

from harness.config.agent_config import McpServer


def _prefix(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def build_mcp_client(server: McpServer) -> MCPClient:
    if server.transport == "stdio":
        if not server.command:
            raise ValueError(f"MCP '{server.name}': falta el comando")
        params = StdioServerParameters(
            command=os.path.expanduser(server.command),
            args=server.args,
            env={**os.environ, **server.env} if server.env else None,
        )
        transport = lambda: stdio_client(params)  # noqa: E731
    elif server.transport == "sse":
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
