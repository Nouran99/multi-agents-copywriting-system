"""Runs the real sign-in code against a local server that answers like Canva's."""

import asyncio
import base64
import hashlib
import json
import os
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

from core import canva_login, mcp_client
from core.config import ConfigError, load_config


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeCanva:
    def __init__(self):
        self.base = f"http://127.0.0.1:{free_port()}"
        self.authorizations = []
        self.token_requests = []
        self.valid = set()  # Access and refresh tokens that still work
        self.expires_in = 3600
        self.deny = False

        mcp = MCPServer("fake-canva")

        @mcp.tool(name="search-designs")
        def search(query: str) -> dict:
            return {"items": [query]}

        mcp_app = mcp.streamable_http_app()

        async def guarded(scope, receive, send):
            token = dict(scope["headers"]).get(b"authorization", b"").decode().removeprefix("Bearer ")
            if token not in self.valid:
                challenge = {"WWW-Authenticate": 'Bearer error="invalid_token"'}
                return await JSONResponse({}, 401, challenge)(scope, receive, send)
            await mcp_app(scope, receive, send)

        self.app = Starlette(
            routes=[
                Route("/authorize", self.authorize),
                Route("/token", self.token, methods=["POST"]),
                Mount("/", guarded),
            ],
            lifespan=lambda _: mcp_app.router.lifespan_context(mcp_app),
        )

    async def authorize(self, request):
        query = dict(request.query_params)
        self.authorizations.append(query)
        answer = {"error": "access_denied"} if self.deny else {"code": "abc"}
        return RedirectResponse(f"{query['redirect_uri']}?{urlencode(answer | {'state': query['state']})}")

    async def token(self, request):
        form = dict(await request.form())
        basic = request.headers.get("authorization", "").removeprefix("Basic ")
        self.token_requests.append((form, base64.b64decode(basic).decode()))
        if form["grant_type"] == "refresh_token":
            if form["refresh_token"] not in self.valid:
                return JSONResponse({"error": "invalid_grant"}, 400)
            self.valid.remove(form["refresh_token"])  # Each one works only once.
        number = len(self.token_requests)
        self.valid |= {f"access-{number}", f"refresh-{number}"}
        tokens = {"access_token": f"access-{number}", "refresh_token": f"refresh-{number}"}
        return JSONResponse(tokens | {"token_type": "Bearer", "expires_in": self.expires_in})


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


@pytest.fixture
def config(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(canva_login, "TOKEN_FILE", tmp_path / ".secrets" / "canva_tokens.json")
    monkeypatch.setattr(webbrowser, "open", lambda url: threading.Thread(target=browse, args=[url]).start())
    monkeypatch.setattr(canva_login.CallbackHandler, "timeout", 0.2)
    config = load_config()
    monkeypatch.setenv("CANVA_CLIENT_ID", "my-id")
    monkeypatch.setenv("CANVA_CLIENT_SECRET", "my-secret")
    monkeypatch.setenv("CANVA_REDIRECT_URI", f"http://127.0.0.1:{free_port()}/oauth/redirect")
    config["canva"] |= {
        "url": f"{fake.base}/mcp",
        "authorize_url": f"{fake.base}/authorize",
        "token_url": f"{fake.base}/token",
    }
    return config


def browse(url):
    """Acts like a real browser: a spare connection, an icon request, then the redirect back."""
    port = int(os.environ["CANVA_REDIRECT_URI"].split(":")[2].split("/")[0])
    with socket.create_connection(("127.0.0.1", port)):
        with httpx.Client(trust_env=False, timeout=20) as http:
            assert http.get(f"http://127.0.0.1:{port}/favicon.ico").status_code == 404
            assert http.get(f"http://127.0.0.1:{port}/oauth/redirect?code=evil&state=wrong").status_code == 400
            http.get(url, follow_redirects=True)


async def search(config):
    async with mcp_client.canva_client(config) as client:
        return await mcp_client.call_tool(client, "search-designs", {"query": "x"})


def test_sign_in_once_then_reuse_the_login(fake, config):
    assert asyncio.run(search(config)) == {"items": ["x"]}
    assert asyncio.run(search(config)) == {"items": ["x"]}

    assert len(fake.authorizations) == len(fake.token_requests) == 1  # The second run used the saved login.
    asked = fake.authorizations[0]
    assert asked["client_id"] == "my-id"
    assert asked["redirect_uri"] == os.environ["CANVA_REDIRECT_URI"]
    assert asked["scope"].split() == config["canva"]["scopes"]
    form, credentials = fake.token_requests[0]
    assert credentials == "my-id:my-secret"
    assert form["code"] == "abc"  # Not the one with the wrong state.
    challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest())
    assert challenge.rstrip(b"=").decode() == asked["code_challenge"]
    if os.name != "nt":
        assert canva_login.TOKEN_FILE.stat().st_mode & 0o777 == 0o600


def test_an_expired_login_is_renewed_without_the_browser(fake, config):
    fake.expires_in = 0
    asyncio.run(search(config))
    fake.expires_in = 3600
    assert asyncio.run(search(config)) == {"items": ["x"]}
    assert len(fake.authorizations) == 1
    assert fake.token_requests[-1][0]["grant_type"] == "refresh_token"


def test_a_token_refused_during_a_run_is_renewed(fake, config):
    async def run():
        async with mcp_client.canva_client(config) as client:
            fake.valid.discard("access-1")
            return await mcp_client.call_tool(client, "search-designs", {"query": "x"})

    assert asyncio.run(run()) == {"items": ["x"]}
    assert len(fake.authorizations) == 1


def test_access_removed_in_canva_needs_a_new_sign_in(fake, config):
    asyncio.run(search(config))
    fake.valid.clear()
    with pytest.raises(BaseException) as caught:
        asyncio.run(search(config))
    assert "python check.py canva" in str(mcp_client.causes(caught.value))
    assert asyncio.run(search(config)) == {"items": ["x"]}
    assert len(fake.authorizations) == 2


def test_new_scopes_need_a_new_sign_in(fake, config):
    asyncio.run(search(config))
    config["canva"]["scopes"] = [*config["canva"]["scopes"], "asset:read"]
    asyncio.run(search(config))
    assert "asset:read" in fake.authorizations[1]["scope"]


def test_a_refused_sign_in_says_why_and_saves_nothing(fake, config):
    fake.deny = True
    with pytest.raises(canva_login.LoginError, match="access_denied"):
        asyncio.run(search(config))
    assert not canva_login.TOKEN_FILE.exists()


def test_a_damaged_login_file_is_ignored(fake, config):
    canva_login.TOKEN_FILE.parent.mkdir()
    canva_login.TOKEN_FILE.write_text(json.dumps(["not", "a", "login"]))
    assert asyncio.run(search(config)) == {"items": ["x"]}


def test_only_this_computer_can_receive_the_code(fake, config, monkeypatch):
    monkeypatch.setenv("CANVA_REDIRECT_URI", "https://example.com/callback")
    with pytest.raises(ConfigError, match="127.0.0.1"):
        asyncio.run(search(config))
    assert not fake.authorizations
