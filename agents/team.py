"""The steps the Manager can choose from. Python keeps the limits here, whatever the Manager asks."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, TypeVar

from pydantic import Field

from agents import copywriter, editor, researcher, strategist
from core.run import Run, RunStopped
from core.state import Post, Round
from core.tools import ToolError

log = logging.getLogger("agents.steps")

ATTEMPTS = 3

IdeaIds = Annotated[list[str], Field(min_length=1, description="Idea IDs, such as I1. Several run at once.")]
Work = TypeVar("Work")


class Team:
    def __init__(self, run: Run):
        self.run = run
        self.state = run.state
        self.limits = run.limits

    async def research(
        self, focus: Annotated[str, Field(description="What to look for, and what to leave out")]
    ) -> dict:
        """Ask the Researcher for trends from the last 7 days. Returns the new trends."""
        if self.state.research_rounds >= self.limits.research_rounds:
            raise ToolError("No research rounds left.")
        log.info("Researching: %s", focus)
        self.state.research_rounds += 1
        try:
            trends = await attempt("Research", lambda: researcher.find_trends(self.run, focus))
        except ToolError as error:
            if self.state.trends:
                raise
            self.state.research_rounds -= 1
            raise RunStopped(f"Research failed completely. {error}") from error
        self.state.trends += trends
        self.run.save()
        log.info("Trends found: %d", len(trends))
        return {"new_trends": [trend.model_dump(exclude={"source_ids"}) for trend in trends], **self.progress()}

    async def create_ideas(
        self,
        count: Annotated[int, Field(ge=1, description="How many ideas you want")],
        guidance: Annotated[str, Field(description="Directions for the Strategist")] = "",
    ) -> dict:
        """Ask the Strategist for post ideas based on the trends. Returns the new ideas."""
        room = self.limits.ideas - len(self.state.posts)
        if not self.state.trends:
            raise ToolError("There are no trends yet. Research first.")
        if room <= 0:
            raise ToolError("No ideas left. Work with the ones you have.")
        try:
            ideas = await attempt("Ideas", lambda: strategist.create_ideas(self.run, min(count, room), guidance))
        except ToolError as error:
            if self.state.posts:
                raise
            raise RunStopped(f"Creating ideas failed completely. {error}") from error
        self.state.posts += [Post(idea=idea) for idea in ideas]
        self.run.save()
        log.info("Ideas created: %d", len(ideas))
        return {"new_ideas": [idea.model_dump() for idea in ideas], **self.progress()}

    async def write(
        self,
        idea_ids: IdeaIds,
        guidance: Annotated[str, Field(description="Extra directions for the Copywriter")] = "",
    ) -> dict:
        """Ask the Copywriter for 2 or 3 versions per idea, or to rewrite rejected ones.

        The Copywriter already gets the Editor's feedback. Review again after a rewrite."""

        async def write_one(post: Post) -> str:
            if post.approved(self.limits.pass_score):
                raise ToolError("Already approved.")
            if post.rounds and not post.rounds[-1].reviewed:
                raise ToolError("Review the last versions first.")
            if len(post.rounds) > self.limits.rewrites:
                raise ToolError("No rewrites left for this idea.")
            versions = await self._attempt_post(
                post, "Writing", lambda: copywriter.write_versions(self.run, post, guidance)
            )
            post.rounds.append(Round(versions=versions))
            log.info("Wrote %d versions of %s: %s", len(versions), post.idea.id, post.idea.title)
            return f"{len(versions)} versions, waiting for review"

        report = await self._for_each(idea_ids, write_one)
        if not any(post.rounds for post in self.state.posts):
            failures = [post.failed for post in self.state.posts if post.failed]
            if failures:
                raise RunStopped(f"Writing failed completely. {failures[0]}")
        return report

    async def review(self, idea_ids: IdeaIds) -> dict:
        """Ask the Editor to check the facts and score the last versions of each idea."""

        async def review_one(post: Post) -> dict:
            if not post.rounds:
                raise ToolError("Nothing is written yet.")
            last = post.rounds[-1]
            if last.reviewed:
                raise ToolError("The last versions are already reviewed.")
            reviewed = await self._attempt_post(post, "Review", lambda: editor.review_round(self.run, post, last))
            post.rounds[-1] = reviewed
            return self._result(post)

        return await self._for_each(idea_ids, review_one)

    def progress(self) -> dict:
        """The numbers the Manager needs to choose the next step."""
        return {
            "approved_posts": len(self.state.approved(self.limits.pass_score)),
            "wanted_posts": self.limits.final_posts,
            "research_rounds_left": self.limits.research_rounds - self.state.research_rounds,
            "new_ideas_left": self.limits.ideas - len(self.state.posts),
        }

    def overview(self) -> dict:
        """Everything so far, to start or resume from."""
        return {
            **self.progress(),
            "trends": [{"id": trend.id, "title": trend.title} for trend in self.state.trends],
            "ideas": [
                {
                    "id": post.idea.id,
                    "title": post.idea.title,
                    "status": post.status(self.limits.pass_score),
                    "rewrites_left": self._rewrites_left(post),
                }
                for post in self.state.posts
            ],
        }

    def _result(self, post: Post) -> dict:
        best = post.best(self.limits.pass_score)
        status = post.status(self.limits.pass_score)
        log.info("Reviewed %s: %s, %d/100", post.idea.id, status, best.review.scores.total)
        result = {"status": status, "score": best.review.scores.total, "comment": best.review.comment}
        if status != "approved":
            result |= {
                "fact_problems": best.review.fact_problems,
                "feedback": post.rounds[-1].feedback,
                "rewrites_left": self._rewrites_left(post),
            }
        return result

    def _rewrites_left(self, post: Post) -> int:
        return self.limits.rewrites - max(len(post.rounds) - 1, 0)

    async def _for_each(self, idea_ids: list[str], work: Callable[[Post], Awaitable[object]]) -> dict:
        """Run one step for several ideas. A problem with one idea does not stop the others."""
        slots = asyncio.Semaphore(self.limits.parallel)

        async def one(idea_id: str) -> object:
            post = self.state.post(idea_id)
            if not post:
                return "ERROR: This idea does not exist."
            if post.failed:
                return f"ERROR: This idea was given up. {post.failed}"
            async with slots:
                try:
                    return await work(post)
                except ToolError as error:
                    return f"ERROR: {error}"
                finally:
                    self.run.save()

        unique = list(dict.fromkeys(idea_ids))
        results = await asyncio.gather(*(one(idea_id) for idea_id in unique))
        return {"results": dict(zip(unique, results, strict=True)), **self.progress()}

    async def _attempt_post(self, post: Post, step: str, work: Callable[[], Awaitable[Work]]) -> Work:
        try:
            return await attempt(f"{step} {post.idea.id}", work)
        except ToolError as error:
            post.failed = str(error)
            raise


async def attempt(step: str, work: Callable[[], Awaitable[Work]]) -> Work:
    """Try a step a few times. AgentError is a ToolError, so this covers agents and services."""
    for number in range(1, ATTEMPTS + 1):
        try:
            return await work()
        except ToolError as error:
            log.warning("%s failed (%d of %d): %s", step, number, ATTEMPTS, error)
            problem = error
    raise ToolError(f"{step} failed {ATTEMPTS} times. {problem}") from problem
