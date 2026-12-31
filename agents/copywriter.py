"""Writes 2 or 3 versions of one post, or rewrites them after a review."""

from pydantic import BaseModel, Field

from core.agent import Agent
from core.run import Run
from core.skills import load_skill
from core.state import Post, Version
from core.tools import as_text

INSTRUCTIONS = """You are the Copywriter in a small team that writes LinkedIn posts for a brand.
You get one idea and its sources. Write 2 or 3 versions of the post in English.

{skill}

# Brand guide
{brand}

# Example posts
Learn the voice from these. Never copy them.

{examples}"""

LINKEDIN_LIMIT = 3000


class Versions(BaseModel):
    versions: list[str] = Field(min_length=2, max_length=3, description="The full text of each version.")


def _check(written: Versions) -> str | None:
    if any(len(text) > LINKEDIN_LIMIT for text in written.versions):
        return f"LinkedIn allows {LINKEDIN_LIMIT} characters per post."
    if len({text.strip() for text in written.versions}) < len(written.versions):
        return "Two versions are the same."
    return None if all(text.strip() for text in written.versions) else "A version is empty."


async def write_versions(run: Run, post: Post, guidance: str) -> list[Version]:
    agent = Agent(
        name="copywriter",
        model=run.models["copywriter"],
        instructions=INSTRUCTIONS.format(
            skill=load_skill("linkedin-post"), brand=run.brand.guide, examples=run.brand.examples
        ),
        result=Versions,
        check=_check,
    )
    task = (
        f"# Idea\n{post.idea.model_dump_json(exclude={'id', 'trend_ids'})}\n\n"
        f"# Sources\n{as_text([source.model_dump() for source in run.state.sources_of(post.idea)])}\n\n"
        f"# Guidance from the Manager\n{guidance or 'none'}"
    )
    if post.rounds:
        last = post.rounds[-1]
        task += (
            "\n\n# Your last versions, with the Editor's review\n"
            f"{last.model_dump_json()}\n\n"
            "Fix every fact problem first, then follow the feedback. Keep what already works."
        )
    written = await agent.run(run.llm, task)
    return [Version(text=text.strip()) for text in written.versions]
