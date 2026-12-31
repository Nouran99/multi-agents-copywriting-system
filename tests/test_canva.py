"""Runs the Canva code against a fake MCP server that answers like Canva's documentation."""

import asyncio

import httpx
import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as ServerToolError

import check
from core import canva
from core.tools import ToolError

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (1080).to_bytes(4) + (1080).to_bytes(4)


def fake_canva(final_status="completed"):
    server = MCPServer("fake-canva")
    server.polls = []

    @server.tool(name="create-design")
    def create(brief: str, user_intent: str) -> dict:
        return {
            "job_id": "job_1",
            "status": "pending",
            "continuation_token": "token_0",
            "polling_policy": {"wait_seconds": 0},
        }

    @server.tool(name="get-create-design-async-job")
    def poll(job_id: str, continuation_token: str, user_intent: str) -> dict:
        server.polls.append(continuation_token)
        if len(server.polls) < 2:
            return {
                "job_id": job_id,
                "status": "in_progress",
                "continuation_token": "token_1",
                "polling_policy": {"wait_seconds": 0},
            }
        if final_status == "failed":
            return {"job_id": job_id, "status": "failed", "failure": {"code": "quota", "message": "No allowance"}}
        return {"job_id": job_id, "status": "completed", "design": {"id": "DAF1", "url": "https://canva.test/d/1"}}

    @server.tool(name="export-design")
    def export(design_id: str, format: dict, user_intent: str) -> dict:
        if design_id != "DAF1":
            raise ServerToolError("license_required")
        return {"job": {"id": "job_2", "status": "success", "urls": ["https://export.test/1.png"]}}

    return server


def with_client(server, action):
    # The SDK wraps errors that leave an open connection, so carry them out by hand.
    async def go():
        async with Client(server) as client:
            try:
                return await action(client), None
            except ToolError as error:
                return None, error

    result, error = asyncio.run(go())
    if error:
        raise error
    return result


@pytest.fixture
def download(monkeypatch):
    def install(response):
        real = httpx.AsyncClient
        transport = httpx.MockTransport(lambda _: response)
        monkeypatch.setattr(canva.httpx, "AsyncClient", lambda **kw: real(**{"transport": transport, **kw}))

    return install


def test_waits_for_the_design_with_the_newest_token():
    server = fake_canva()
    design = with_client(server, lambda c: canva.create_design(c, "brief"))
    assert design["id"] == "DAF1"
    assert server.polls == ["token_0", "token_1"]


def test_failed_design_gives_canvas_reason():
    with pytest.raises(ToolError, match="No allowance"):
        with_client(fake_canva("failed"), lambda c: canva.create_design(c, "brief"))


def test_design_timeout():
    with pytest.raises(ToolError, match="not ready"):
        with_client(fake_canva(), lambda c: canva.create_design(c, "brief", timeout=-1))


def test_export_saves_the_png(tmp_path, download):
    download(httpx.Response(200, content=PNG))
    path = tmp_path / "post" / "design.png"
    assert with_client(fake_canva(), lambda c: canva.export_png(c, "DAF1", path)) == (1080, 1080)
    assert path.read_bytes() == PNG


@pytest.mark.parametrize("response", [httpx.Response(403), httpx.Response(200, content=b"<html>")])
def test_bad_download_saves_nothing(tmp_path, download, response):
    download(response)
    path = tmp_path / "design.png"
    with pytest.raises(ToolError):
        with_client(fake_canva(), lambda c: canva.export_png(c, "DAF1", path))
    assert not path.exists()


def test_tool_error_is_reported(tmp_path):
    with pytest.raises(ToolError, match="license_required"):
        with_client(fake_canva(), lambda c: canva.export_png(c, "OTHER", tmp_path / "x.png"))


def test_check_needs_the_canva_tools(monkeypatch, capsys):
    monkeypatch.setattr(check, "canva_client", lambda _: Client(fake_canva()))
    assert asyncio.run(check.check_canva({}, design=False)) is True
    monkeypatch.setattr(check, "canva_client", lambda _: Client(MCPServer("empty")))
    assert asyncio.run(check.check_canva({}, design=False)) is False
    assert "create-design" in capsys.readouterr().out
