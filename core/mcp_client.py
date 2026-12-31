"""Connections to the MCP servers, and a helper to read their results."""

import json

from mcp import Client, MCPError
from mcp.client.oauth import BearerAuth, BrowserAuth, FileOAuthStore, RegisteredClient, ServerSettings
from mcp.types import CallToolResult

from core.config import ROOT, secret
from core.tools import ToolError


def tavily_client(config: dict) -> Client:
    return _client(config["tavily"]["url"], BearerAuth(secret("TAVILY_API_KEY")))


def canva_client(config: dict) -> Client:
    """Opens the browser to sign in the first time, then reuses the saved login."""
    return _client(config["canva"]["url"], canva_auth(config["canva"]))


def _client(url: str, auth) -> Client:
    # Without this setting, one network error closes the connection and ends the whole run.
    return Client(url, auth=auth, keep_open_on_network_error=True)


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
    try:
        result = await client.call_tool(name, arguments, read_timeout_seconds=timeout)
    except MCPError as error:  # Includes timeouts and lost connections.
        raise ToolError(f"{name} failed: {error}") from error
    return read_result(name, result)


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


def causes(error: BaseException) -> list[BaseException]:
    """The real errors: an MCP connection wraps whatever happens inside it in groups."""
    if isinstance(error, BaseExceptionGroup):
        return [cause for inner in error.exceptions for cause in causes(inner)]
    return [error]
