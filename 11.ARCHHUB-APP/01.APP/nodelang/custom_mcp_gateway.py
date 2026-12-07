"""The person's own MCP servers as two agent tools (mcp_tools, mcp_call), from the one owner custom_mcp.

integrations.py is the one definition: the ArchHub agent server registers it with every integration, and run as
a module it is a stdio MCP server of its own for agents whose MCP client carries no ArchHub session
(OpenCode adds it through ctx.mcp.transform). It needs no session identity and enrolls nothing; every
call still passes connector.call's decide().
"""
from __future__ import annotations


def mcp_tools(server_id: str = "") -> dict:
    """The person's own MCP servers (Settings > Connections) and, for one server_id, its live tools."""
    from .custom_mcp import agent_tools
    return agent_tools(server_id)


def mcp_call(server_id: str, tool: str, arguments: dict | None = None) -> dict:
    """Call one tool of the person's own MCP server; sends and writes wait on the same decision as any connector."""
    from .custom_mcp import agent_call
    return agent_call(server_id, tool, arguments)


def register_tools(server):
    """mcp_tools and mcp_call as integrations.py declares them (the one definition, D-076)."""
    from . import integrations
    for row in integrations.rows('mcp'):
        for spec in row['tools']:
            server.add_tool(integrations.mcp_function(spec, server), name=spec['name'],
                            description=integrations.describe(spec), annotations=integrations.annotations(spec))
    return server


def main():
    from .hidden_children import install
    install()  # OpenCode (Bun) starts this under pythonw: the person's MCP servers open no console
    from mcp.server.fastmcp import FastMCP
    register_tools(FastMCP("archhub-tools")).run()


if __name__ == "__main__":
    main()
