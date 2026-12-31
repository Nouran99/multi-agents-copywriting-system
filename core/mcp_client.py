"""Connections to the MCP servers, and a helper to read their results."""

import json

from mcp import Client
from mcp.client.oauth import BearerAuth, BrowserAuth, FileOAuthStore, RegisteredClient, ServerSettings
from mcp.types import CallToolResult

from core.config import ROOT, secret


class ToolError(Exception):
    """An MCP tool reported a failure."""


def tavily_client(config: dict) -> Client:
    return Client(config["tavily"]["url"], auth=BearerAuth(secret("TAVILY_API_KEY")))


def canva_client(config: dict) -> Client:
    """Opens the browser to sign in the first time, then reuses the saved login."""
    return Client(config["canva"]["url"], auth=canva_auth(config["canva"]))


def canva_auth(canva: dict) -> BrowserAuth:
    settings = ServerSettings(
        client=RegisteredClient(
            issuer=canva["issuer"],
            client_id=secret("CANVA_CLIENT_ID"),
            client_secret=secret("CANVA_CLIENT_SECRET"),
        ),
        scopes=canva["scopes"],
        redirect_uri=canva["redirect_uri"],
        allow_fixed_redirect_uri=True,  # Canva needs the exact URL registered in its portal.
    )
    return BrowserAuth(
        "LinkedIn Copywriting Agent",
        # Not encrypted: on Mac and Linux only your user can read this folder's file.
        store=FileOAuthStore(ROOT / ".secrets", encryption_key=None),
        server_settings={canva["url"]: settings},
    )


async def call_tool(client: Client, name: str, arguments: dict, timeout: float = 120) -> dict:
    """Call an MCP tool and return its result as a dictionary."""
    return read_result(name, await client.call_tool(name, arguments, read_timeout_seconds=timeout))


def read_result(name: str, result: CallToolResult) -> dict:
    text = "\n".join(block.text for block in result.content if block.type == "text")
    if result.is_error:
        raise ToolError(f"{name} failed: {text[:500]}")
    if isinstance(result.structured_content, dict):
        return result.structured_content
    try:
        data = json.loads(text)
    except ValueError:
        data = text
    return data if isinstance(data, dict) else {"text": text}
