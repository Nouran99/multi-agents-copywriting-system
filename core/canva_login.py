"""Signs in to Canva with OAuth 2.0 and PKCE, saves the login, and renews it when it expires.

The first time, it opens the browser. Later runs use the login saved in .secrets/canva_tokens.json.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import httpx

from core.config import ROOT, ConfigError, secret

TOKEN_FILE = ROOT / ".secrets" / "canva_tokens.json"
LOGIN_TIMEOUT = 300  # Seconds to approve the app in the browser
RENEW_EARLY = 60  # Seconds before the login expires


class LoginError(Exception):
    """Canva did not accept the sign-in."""


class CanvaLogin:
    def __init__(self, canva: dict):
        self.canva = canva
        self.client_id = secret("CANVA_CLIENT_ID")
        self.client_secret = secret("CANVA_CLIENT_SECRET")
        self.redirect_uri = os.environ.get("CANVA_REDIRECT_URI", "").strip() or canva["redirect_uri"]
        self.saved = self._load()
        self.lock = asyncio.Lock()  # Canva accepts each refresh token only once.

    async def start(self) -> None:
        """Make sure there is a working login. Opens the browser only if the saved one can't be used."""
        if self.saved and not self._expired():
            return
        if self.saved:
            try:
                return await self._renew()
            except LoginError:
                pass  # Too old, or access was removed in Canva: sign in again.
        await self._sign_in()

    async def token(self) -> str:
        """The access token for the next request."""
        async with self.lock:
            if self._expired():
                await self._renew()
            return self.saved["access_token"]

    async def rejected(self, token: str) -> None:
        """Canva refused this token before its time, so get a new one."""
        async with self.lock:
            if token == self.saved["access_token"]:
                await self._renew()

    async def _sign_in(self) -> None:
        verifier = secrets.token_urlsafe(72)
        state = secrets.token_urlsafe(32)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        url = f"{self.canva['authorize_url']}?" + urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "scope": " ".join(self.canva["scopes"]),
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": self.canva["url"],
            },
            quote_via=quote,
        )
        with callback_server(self.redirect_uri, state) as server:
            print(f"Opening Canva in your browser. If nothing opens, paste this link:\n\n{url}\n", flush=True)
            webbrowser.open(url)
            code = await wait_for_code(server)
        await self._get_tokens(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": self.redirect_uri,
            }
        )

    async def _renew(self) -> None:
        try:
            await self._get_tokens({"grant_type": "refresh_token", "refresh_token": self.saved["refresh_token"]})
        except LoginError as error:
            TOKEN_FILE.unlink(missing_ok=True)  # The next run signs in again.
            raise LoginError(f"The saved login no longer works. Run: python check.py canva. {error}") from error

    async def _get_tokens(self, form: dict) -> None:
        try:
            async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "linkedin-copywriting-agent/0.1"}) as http:
                response = await http.post(
                    self.canva["token_url"],
                    data=form | {"resource": self.canva["url"]},
                    auth=(self.client_id, self.client_secret),
                )
        except httpx.TransportError as error:
            raise ConnectionError(f"Could not reach Canva to sign in: {type(error).__name__}") from error
        if response.status_code >= 500:
            raise ConnectionError(f"Canva's sign-in has a problem (HTTP {response.status_code}). Try again later.")
        if not response.is_success:
            raise LoginError(f"Canva refused the login with HTTP {response.status_code}: {response.text[:300]}")
        tokens = response.json()  # Canva sends a new refresh token each time.
        self.saved = {
            "client_id": self.client_id,
            "scopes": self.canva["scopes"],
            "access_token": tokens["access_token"],
            "refresh_token": tokens.get("refresh_token") or form.get("refresh_token"),
            "expires_at": time.time() + tokens.get("expires_in", 3600),
        }
        self._save()

    def _expired(self) -> bool:
        return time.time() > self.saved["expires_at"] - RENEW_EARLY

    def _load(self) -> dict | None:
        try:
            saved = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
            same_app = saved["client_id"] == self.client_id and saved["scopes"] == self.canva["scopes"]
            return saved if same_app and saved["access_token"] and saved["expires_at"] else None
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            return None

    def _save(self) -> None:
        TOKEN_FILE.parent.mkdir(mode=0o700, exist_ok=True)
        # On Mac and Linux only your user can read this file.
        descriptor = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(self.saved, file, indent=2)


class CallbackServer(HTTPServer):
    """Waits on this computer for the browser to come back from Canva."""

    allow_reuse_address = os.name != "nt"  # On Windows this would let two programs share the port.
    timeout = 0.2
    code = error = None
    path = state = ""


class CallbackHandler(BaseHTTPRequestHandler):
    timeout = 2  # Browsers open spare connections and send nothing on them.

    def do_GET(self):
        url = urlsplit(self.path)
        query = dict(parse_qsl(url.query))
        if url.path != self.server.path:
            self.reply(404, "Not found.")  # For example, the browser asking for an icon.
        elif not hmac.compare_digest(query.get("state", "").encode(), self.server.state.encode()):
            self.reply(400, "This link is not from the current sign-in. Start again from the terminal.")
        elif "error" in query:
            self.server.error = f"{query['error']} {query.get('error_description', '')}".strip()
            self.reply(400, "Canva did not approve the sign-in. See your terminal.")
        elif query.get("code"):
            self.server.code = query["code"]
            self.reply(200, "Signed in to Canva. You can close this tab.")
        else:
            self.reply(400, "Canva sent no authorization code.")

    def reply(self, status: int, message: str) -> None:
        body = message.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # The default log would print the authorization code.


def callback_server(redirect_uri: str, state: str) -> CallbackServer:
    target = urlsplit(redirect_uri)
    if target.scheme != "http" or target.hostname != "127.0.0.1" or not target.port:
        raise ConfigError("CANVA_REDIRECT_URI must look like http://127.0.0.1:3001/oauth/redirect")
    try:
        server = CallbackServer((target.hostname, target.port), CallbackHandler)
    except OSError as error:
        raise ConfigError(f"Port {target.port} is in use ({error.strerror}). Close the program using it.") from error
    server.path, server.state = target.path or "/", state
    return server


async def wait_for_code(server: CallbackServer) -> str:
    deadline = time.monotonic() + LOGIN_TIMEOUT
    while server.code is None and server.error is None:
        if time.monotonic() > deadline:
            raise LoginError("No answer from Canva within 5 minutes. Run the command again.")
        server.handle_request()
        await asyncio.sleep(0)  # Lets Ctrl+C stop the wait.
    if server.error:
        raise LoginError(f"Canva refused the sign-in: {server.error}")
    return server.code
