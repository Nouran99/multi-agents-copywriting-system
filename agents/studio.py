"""Makes the images for the final posts. Each design is paid for with Canva AI allowance, so nothing is repeated."""

import logging
from pathlib import Path

from mcp import Client

from agents.designer import plan_design
from agents.team import attempt
from core.canva import create_design, export_png
from core.run import Run
from core.state import Post
from core.tools import ToolError

log = logging.getLogger("agents.steps")


def without_image(run: Run) -> list[Post]:
    posts = [run.state.post(idea_id) for idea_id in run.state.finals]
    return [post for post in posts if not run.image(post).exists()]


async def make_designs(run: Run, canva: Client, count: int) -> None:
    """Design the best `count` posts that have no image yet. A failed design never stops the others."""
    for post in without_image(run)[:count]:
        try:
            await _make_design(run, canva, post)
        except ToolError as error:
            log.warning("No image for %s: %s", post.idea.id, error)
            if post.design:
                post.design.error = str(error)
        run.save()


async def _make_design(run: Run, canva: Client, post: Post) -> None:
    if not post.design:
        post.design = await attempt(f"Planning the image of {post.idea.id}", lambda: plan_design(run, post))
        run.save()
    design = post.design
    design.error = ""
    if not design.url:  # Canva is asked only once: a second try would use allowance again.
        log.info('Designing %s: "%s". This can take a few minutes', post.idea.id, design.headline)
        made = await create_design(canva, design.brief)
        design.id, design.url = made["id"], made["url"]
        run.save()
    await _download(run, canva, post, run.image(post))


async def _download(run: Run, canva: Client, post: Post, path: Path) -> None:
    """Downloading is free, so it can be tried again."""

    async def once() -> tuple[int, int]:
        return await export_png(canva, post.design.id, path)

    post.design.width, post.design.height = await attempt(f"Downloading the image of {post.idea.id}", once)
    log.info("Image saved for %s", post.idea.id)
