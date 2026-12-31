"""Checks facts, scores every version, and chooses the final posts."""

import re

from pydantic import BaseModel, Field

from core.agent import Agent
from core.run import Run
from core.skills import load_skill
from core.state import Post, Round, Version, VersionReview
from core.tools import as_text

REVIEW = """You are the Editor in a small team that writes LinkedIn posts for a brand.
You did not write these posts. Check the facts first, then score each version.

{facts}

{scoring}

# Brand guide
{brand}

# Example posts
These show the voice the brand approved.

{examples}"""

CHOOSE = """You are the Editor in a small team that writes LinkedIn posts for a brand.
All these posts passed the review. Choose the ones to publish.
Prefer strong posts, but avoid two that make the same point or use the same trend in the same way.

# Brand guide
{brand}"""


class Review(BaseModel):
    reviews: list[VersionReview] = Field(description="One review per version, in the same order.")
    feedback: str = Field(description="What the writer should change to reach a pass, most important first.")


class Choice(BaseModel):
    idea_ids: list[str] = Field(description="The chosen posts, best first.")


async def review_round(run: Run, post: Post, last: Round) -> Round:
    sources = run.state.sources_of(post.idea)
    evidence = run.brand.guide + as_text([source.model_dump(exclude={"id", "url"}) for source in sources])
    versions = [
        {"version": number, "text": version.text, "numbers_not_found": missing_numbers(version.text, evidence)}
        for number, version in enumerate(last.versions, 1)
    ]

    def check(review: Review) -> str | None:
        expected = len(last.versions)
        return None if len(review.reviews) == expected else f"Give exactly {expected} reviews, one per version."

    agent = Agent(
        name="editor",
        model=run.models["editor"],
        instructions=REVIEW.format(
            facts=load_skill("fact-check"),
            scoring=load_skill("post-scoring"),
            brand=run.brand.guide,
            examples=run.brand.examples,
        ),
        result=Review,
        check=check,
    )
    review = await agent.run(
        run.llm,
        f"# Idea\n{post.idea.model_dump_json(exclude={'id', 'trend_ids'})}\n\n"
        f"# Sources\n{as_text([source.model_dump() for source in sources])}\n\n"
        f"# Versions\n{as_text(versions)}\n\n"
        "`numbers_not_found` lists numbers a program could not find in the sources or the brand guide. "
        "Each one is a fact problem, unless it is clearly advice or a labelled example.",
    )
    reviewed = [
        Version(text=version.text, review=result) for version, result in zip(last.versions, review.reviews, strict=True)
    ]
    return Round(versions=reviewed, feedback=review.feedback)


async def choose_finals(run: Run, approved: list[Post]) -> list[str]:
    count = run.limits.final_posts
    ids = {post.idea.id for post in approved}

    def check(choice: Choice) -> str | None:
        chosen = choice.idea_ids
        if len(chosen) != count or len(set(chosen)) != count or not set(chosen) <= ids:
            return f"Choose exactly {count} different posts from: {', '.join(sorted(ids))}."
        return None

    agent = Agent(
        name="editor",
        model=run.models["editor"],
        instructions=CHOOSE.format(brand=run.brand.guide),
        result=Choice,
        check=check,
    )
    posts = []
    for post in approved:
        best = post.best(run.limits.pass_score)
        posts.append(
            {
                "idea_id": post.idea.id,
                "angle": post.idea.angle,
                "trend_ids": post.idea.trend_ids,
                "score": best.review.scores.total,
                "text": best.text,
            }
        )
    choice = await agent.run(run.llm, f"Choose the best {count} posts.\n\n# Posts\n{as_text(posts)}")
    return choice.idea_ids


def missing_numbers(text: str, evidence: str) -> list[str]:
    """Numbers in a post that appear nowhere in its evidence. List markers such as "1." don't count."""
    text = re.sub(r"^\s*\d+[.)]\s", "", text, flags=re.MULTILINE)
    known = set(_numbers(evidence))
    return [number for number in dict.fromkeys(_numbers(text)) if number not in known]


def _numbers(text: str) -> list[str]:
    return [number.replace(",", "") for number in re.findall(r"\d+(?:[.,]\d+)*", text)]
