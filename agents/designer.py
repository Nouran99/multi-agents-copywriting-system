"""Plans the image for a post. It never sees Canva: Python checks the plan first, then makes the design."""

from pydantic import BaseModel, Field

from agents.editor import missing_numbers
from core.agent import Agent
from core.run import Run
from core.skills import load_skill
from core.state import Design, Post

INSTRUCTIONS = """You are the Designer in a small team that writes LinkedIn posts for a brand.
Plan one square image for a finished post. A design tool will make it from your words alone, once.

{skill}

# Brand guide
{brand}

# Design guide
{design}"""

MAX_WORDS = 8


class Plan(BaseModel):
    headline: str = Field(description=f"The text on the image, {MAX_WORDS} words at most.")
    emphasis: str = Field(description="The word or phrase in the headline to highlight, or empty for none.")
    direction: str = Field(min_length=50, description="How the image looks: layout, colours, fonts, what to avoid.")


async def plan_design(run: Run, post: Post) -> Design:
    text = post.best(run.limits.pass_score).text

    def check(plan: Plan) -> str | None:
        words = len(plan.headline.split())
        if not 1 <= words <= MAX_WORDS:
            return f"The headline has {words} words. Use 1 to {MAX_WORDS}."
        if plan.emphasis not in plan.headline:
            return "The emphasis must be copied exactly from the headline."
        unknown = missing_numbers(plan.headline, text)
        return f"These numbers are not in the post: {', '.join(unknown)}." if unknown else None

    agent = Agent(
        name="designer",
        model=run.models["designer"],
        instructions=INSTRUCTIONS.format(
            skill=load_skill("post-image"),
            brand=run.brand.guide,
            design=run.brand.design_guide or "None. Follow the visual style in the brand guide.",
        ),
        result=Plan,
        check=check,
    )
    plan = await agent.run(run.llm, f"# Post\n{text}")
    return Design(headline=plan.headline, brief=_brief(plan))


def _brief(plan: Plan) -> str:
    """The parts that must always be right are written by Python."""
    emphasis = f'Highlight only "{plan.emphasis}" in the headline.\n' if plan.emphasis else ""
    return (
        "One square 1:1 image, 1080 x 1080 px, a single page, for a LinkedIn post.\n"
        f'The headline is exactly: "{plan.headline}"\n'
        f"{emphasis}{plan.direction.strip()}"
    )
