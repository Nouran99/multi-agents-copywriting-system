"""Turns trends into post ideas."""

from pydantic import BaseModel, Field

from core.agent import Agent
from core.run import Run
from core.skills import load_skill
from core.state import Idea
from core.tools import as_text

INSTRUCTIONS = """You are the Strategist in a small team that writes LinkedIn posts for a brand.
Turn the trends into post ideas.

{skill}

# Brand guide
{brand}"""


class NewIdea(BaseModel):
    title: str = Field(max_length=80, description="A short working title. It is also used as a folder name.")
    angle: str = Field(description="The one claim or question the post makes.")
    reader_problem: str = Field(description="The problem the reader has, in their words.")
    trend_ids: list[str] = Field(min_length=1, description="IDs of the trends it uses, such as T1.")


class NewIdeas(BaseModel):
    ideas: list[NewIdea] = Field(min_length=1)


async def create_ideas(run: Run, count: int, guidance: str) -> list[Idea]:
    state = run.state
    known = {trend.id for trend in state.trends}

    def check(new: NewIdeas) -> str | None:
        if len(new.ideas) > count:
            return f"Give at most {count} ideas."
        unknown = {trend for idea in new.ideas for trend in idea.trend_ids} - known
        return f"These trends do not exist: {', '.join(sorted(unknown))}." if unknown else None

    agent = Agent(
        name="strategist",
        model=run.models["strategist"],
        instructions=INSTRUCTIONS.format(skill=load_skill("post-ideas"), brand=run.brand.guide),
        result=NewIdeas,
        check=check,
    )
    new = await agent.run(
        run.llm,
        f"Create up to {count} ideas.\n"
        f"Topic: {state.topic or 'none given'}\n"
        f"Guidance from the Manager: {guidance or 'none'}\n\n"
        f"# Trends\n{as_text([trend.model_dump(exclude={'source_ids'}) for trend in state.trends])}\n\n"
        f"# Ideas already in this run\n{as_text([post.idea.angle for post in state.posts])}\n\n"
        f"# Past ideas, not to be repeated\n{as_text(run.brand.past_ideas())}",
    )
    first = len(state.posts) + 1
    return [Idea(id=f"I{number}", **idea.model_dump()) for number, idea in enumerate(new.ideas, first)]
