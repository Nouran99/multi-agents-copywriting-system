"""Runs the real sign-in code against a local server set up like Canva's.

Copied from Canva's published metadata: S256 PKCE, no client registration, and no `iss` support.
"""

import asyncio
import base64
import hashlib
import socket
import threading
import time
import webbrowser
from urllib.parse import urlencode

import httpx
import pytest
import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Mount, Route

from core import mcp_client
from core.config import load_config


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeCanva:
    def __init__(self):
        self.base = f"http://127.0.0.1:{free_port()}"
        self.authorizations = []
        self.token_requests = []

        mcp = MCPServer("fake-canva")

        @mcp.tool(name="search-designs")
        def search(query: str) -> dict:
            return {"items": [query]}

        mcp_app = mcp.streamable_http_app()

        async def guarded(scope, receive, send):
            headers = dict(scope["headers"])
            if headers.get(b"authorization") != b"Bearer good-token":
                url = f"{self.base}/.well-known/oauth-protected-resource/mcp"
                challenge = {"WWW-Authenticate": f'Bearer resource_metadata="{url}"'}
                return await JSONResponse({}, 401, challenge)(scope, receive, send)
            await mcp_app(scope, receive, send)

        self.app = Starlette(
            routes=[
                Route("/.well-known/oauth-protected-resource/mcp", self.resource_metadata),
                Route("/.well-known/oauth-authorization-server", self.server_metadata),
                Route("/authorize", self.authorize),
                Route("/token", self.token, methods=["POST"]),
                Mount("/", guarded),
            ],
            lifespan=lambda _: mcp_app.router.lifespan_context(mcp_app),
        )

    async def resource_metadata(self, request):
        return JSONResponse({"resource": f"{self.base}/mcp", "authorization_servers": [self.base]})

    async def server_metadata(self, request):
        return JSONResponse(
            {
                "issuer": self.base,
                "authorization_endpoint": f"{self.base}/authorize",
                "token_endpoint": f"{self.base}/token",
                "response_types_supported": ["code"],
                "code_challenge_methods_supported": ["S256"],
            }
        )

    async def authorize(self, request):
        query = dict(request.query_params)
        self.authorizations.append(query)
        return RedirectResponse(f"{query['redirect_uri']}?{urlencode({'code': 'abc', 'state': query['state']})}")

    async def token(self, request):
        form = dict(await request.form())
        basic = request.headers.get("authorization", "").removeprefix("Basic ")
        self.token_requests.append((form, base64.b64decode(basic).decode()))
        return JSONResponse({"access_token": "good-token", "token_type": "Bearer", "expires_in": 3600})


@pytest.fixture
def fake():
    server_app = FakeCanva()
    port = int(server_app.base.rsplit(":", 1)[1])
    server = uvicorn.Server(uvicorn.Config(server_app.app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield server_app
    server.should_exit = True
    thread.join(5)


def test_sign_in_once_then_reuse_the_login(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_client, "ROOT", tmp_path)
    monkeypatch.setenv("CANVA_CLIENT_ID", "my-id")
    monkeypatch.setenv("CANVA_CLIENT_SECRET", "my-secret")
    monkeypatch.setattr(webbrowser, "open", lambda url: httpx.get(url, follow_redirects=True, trust_env=False))
    config = load_config()
    redirect_uri = f"http://127.0.0.1:{free_port()}/callback"
    config["canva"] |= {"url": f"{fake.base}/mcp", "issuer": fake.base, "redirect_uri": redirect_uri}

    async def search():
        async with mcp_client.canva_client(config) as client:
            return await mcp_client.call_tool(client, "search-designs", {"query": "x"})

    assert asyncio.run(search()) == {"items": ["x"]}
    assert asyncio.run(search()) == {"items": ["x"]}

    assert len(fake.authorizations) == 1  # The second run used the saved login.
    asked = fake.authorizations[0]
    assert asked["client_id"] == "my-id"
    assert asked["redirect_uri"] == redirect_uri
    assert "profile:read" in asked["scope"].split()
    form, credentials = fake.token_requests[0]
    assert credentials == "my-id:my-secret"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest())
    assert challenge.rstrip(b"=").decode() == asked["code_challenge"]
