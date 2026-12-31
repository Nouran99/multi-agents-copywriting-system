"""Chooses the next step until there are enough approved posts, then the Editor picks the final ones."""

import logging

from pydantic import BaseModel, Field

from agents.editor import choose_finals
from agents.team import Team
from core.agent import Agent, AgentError
from core.run import Run
from core.tools import as_text, tool

log = logging.getLogger("agents.steps")

INSTRUCTIONS = """You are the Manager of a small team that writes LinkedIn posts for a brand.
Your goal is {wanted} approved posts. You do not write or judge posts yourself: your tools are your team.

# How the work usually goes
1. research: find trends for the topic.
2. create_ideas: ask for more ideas than you need, because some will be rejected.
3. write: send all new ideas in one call.
4. review: send everything that was written in one call.
5. write again for rejected ideas that are worth saving, then review them again.

# How to decide
- Read each result before you choose the next step.
- Research again if the trends are weak or miss the topic, and say what to look for instead.
- Rewrite an idea when its problems can be fixed. If the idea itself is weak, leave it and try another.
- Give short, specific guidance. The Copywriter already sees the Editor's feedback.
- An approved post needs nothing more.
- Finish as soon as you have {wanted} approved posts.
- With fewer, finish only when nothing useful is left to try, and explain why in `reason`.
  Fewer good posts are better than a weak one.

# Brand guide
{brand}"""


class Finish(BaseModel):
    reason: str = Field(default="", description="Required with fewer posts than wanted: why there are not more.")


async def make_posts(run: Run) -> None:
    """Run the whole team. The result is in `run.state`."""
    if len(run.state.approved(run.limits.pass_score)) < run.limits.final_posts:
        run.state.reason = await _manage(run)
    run.state.finals = await _choose(run)
    run.save()


async def _manage(run: Run) -> str:
    team = Team(run)

    def check(finish: Finish) -> str | None:
        enough = len(run.state.approved(run.limits.pass_score)) >= run.limits.final_posts
        return None if enough or finish.reason.strip() else "Explain in `reason` why there are fewer posts."

    manager = Agent(
        name="manager",
        model=run.models["manager"],
        instructions=INSTRUCTIONS.format(wanted=run.limits.final_posts, brand=run.brand.guide),
        result=Finish,
        tools=[tool(team.research), tool(team.create_ideas), tool(team.write), tool(team.review)],
        max_tool_calls=run.limits.manager_steps,
        check=check,
    )
    topic = run.state.topic or "none given, so choose from the main themes in the brand guide"
    finish = await manager.run(run.llm, f"Topic: {topic}\n\n# Work so far\n{as_text(team.overview())}")
    enough = len(run.state.approved(run.limits.pass_score)) >= run.limits.final_posts
    return "" if enough else finish.reason.strip()


async def _choose(run: Run) -> list[str]:
    """Best first. The Editor only has to choose when there are more approved posts than we need."""
    wanted, pass_score = run.limits.final_posts, run.limits.pass_score
    approved = run.state.approved(pass_score)
    approved.sort(key=lambda post: post.best(pass_score).review.scores.total, reverse=True)
    if len(approved) > wanted:
        try:
            return await choose_finals(run, approved)
        except AgentError as error:
            log.warning("The Editor could not choose, so the highest scores win. %s", error)
    return [post.idea.id for post in approved[:wanted]]
