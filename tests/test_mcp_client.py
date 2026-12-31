import asyncio

from mcp import Client
from mcp.server.mcpserver import MCPServer

from core.mcp_client import call_tool
from core.tools import ToolError


def test_a_timeout_becomes_a_tool_error():
    server = MCPServer("slow")

    @server.tool()
    async def slow() -> str:
        await asyncio.sleep(5)
        return "late"

    async def go():
        async with Client(server) as client:
            try:
                await call_tool(client, "slow", {}, timeout=0.05)
            except ToolError as error:
                return str(error)

    assert "slow failed" in asyncio.run(go())
