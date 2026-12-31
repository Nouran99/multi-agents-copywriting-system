"""Creates one Canva design and downloads it as a PNG."""

import asyncio
import time
from pathlib import Path

import httpx
from mcp import Client

from core.mcp_client import call_tool
from core.tools import ToolError

REQUIRED_TOOLS = {"create-design", "get-create-design-async-job", "export-design"}


async def create_design(client: Client, brief: str, timeout: float = 600) -> dict:
    """Start a design and wait for it. Uses Canva AI allowance. Returns its `id` and `url`."""
    job = await call_tool(client, "create-design", {"brief": brief, "user_intent": "Create a LinkedIn post image"})
    job_id = job.get("job_id")
    deadline = time.monotonic() + timeout

    while job.get("status") != "completed":
        if job.get("status") == "failed":
            raise ToolError(f"Canva could not create the design: {job.get('failure')}")
        if not job_id or not job.get("continuation_token"):
            raise ToolError(f"Unexpected answer from Canva: {str(job)[:500]}")
        if time.monotonic() > deadline:
            raise ToolError(f"The design was not ready after {timeout:.0f} seconds (job {job_id}).")
        await asyncio.sleep(job.get("polling_policy", {}).get("wait_seconds", 15))
        job = await call_tool(
            client,
            "get-create-design-async-job",
            {
                "job_id": job_id,
                "continuation_token": job["continuation_token"],
                "user_intent": "Check whether the LinkedIn post image is ready",
            },
        )
    return job["design"]


async def export_png(client: Client, design_id: str, path: Path) -> tuple[int, int]:
    """Save the design as a PNG and return its width and height."""
    result = await call_tool(
        client,
        "export-design",
        {"design_id": design_id, "format": {"type": "png"}, "user_intent": "Download the LinkedIn post image"},
    )
    job = result.get("job", result)
    if not job.get("urls"):
        raise ToolError(f"Canva did not return a download link: {str(result)[:500]}")

    # The link expires, so download it now and never save it.
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as http:
        response = await http.get(job["urls"][0])
    if not response.is_success:
        raise ToolError(f"The download failed with HTTP {response.status_code}.")
    size = png_size(response.content)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(response.content)
    return size


def png_size(data: bytes) -> tuple[int, int]:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ToolError("The downloaded file is not a PNG.")
    return int.from_bytes(data[16:20]), int.from_bytes(data[20:24])
