"""Finds what happened this week that the brand's audience would care about."""

from datetime import date
from typing import Annotated

from pydantic import BaseModel, Field

from core.agent import Agent
from core.run import Run
from core.search import Kind, search
from core.skills import load_skill
from core.state import Trend
from core.tools import ToolError, as_text, tool

INSTRUCTIONS = """You are the Researcher in a small team that writes LinkedIn posts for a brand.
Find recent trends the team can write about. Every trend must come from your search results.

{skill}

# Brand guide
{brand}"""


class FoundTrend(BaseModel):
    title: str
    summary: str = Field(description="What happened, with exact numbers and names. Only what the sources say.")
    why_it_matters: str = Field(description="One sentence: why this brand's audience should care.")
    source_ids: list[str] = Field(min_length=1, description="IDs of the search results, such as S1.")


class FoundTrends(BaseModel):
    trends: list[FoundTrend] = Field(max_length=10)


async def find_trends(run: Run, focus: str) -> list[Trend]:
    state = run.state
    seen: set[str] = set()
    searches = 0
    problem = "Search before you finish."

    @tool
    async def search_web(
        query: Annotated[str, Field(description="A short search query, in English or Arabic")],
        kind: Annotated[Kind, Field(description="news for news sites, general for articles and reports")] = "news",
    ) -> list[dict]:
        """Search pages published in the last 7 days. `date` is null when the page gave none."""
        nonlocal searches, problem
        try:
            results = await search(run, query, kind)
        except ToolError as error:
            problem = f"No search has worked. {error}"
            raise
        searches += 1
        seen.update(source.id for source in results)
        return [source.model_dump() for source in results]

    def check(found: FoundTrends) -> str | None:
        if not searches:
            return problem
        unknown = {source for trend in found.trends for source in trend.source_ids} - seen
        return f"These sources are not in your results: {', '.join(sorted(unknown))}." if unknown else None

    agent = Agent(
        name="researcher",
        model=run.models["researcher"],
        instructions=INSTRUCTIONS.format(skill=load_skill("trend-research"), brand=run.brand.guide),
        result=FoundTrends,
        tools=[search_web],
        max_tool_calls=run.limits.tool_calls,
        check=check,
    )
    found = await agent.run(
        run.llm,
        f"Today is {date.today():%d %B %Y}.\n"
        f"Topic: {state.topic or 'none given, so choose from the main themes in the brand guide'}\n"
        f"Focus: {focus}\n"
        f"Trends we already have: {as_text([trend.title for trend in state.trends])}",
    )
    first = len(state.trends) + 1
    return [Trend(id=f"T{number}", **trend.model_dump()) for number, trend in enumerate(found.trends, first)]
