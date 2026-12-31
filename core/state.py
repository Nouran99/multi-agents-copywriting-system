"""Everything a run knows. It is saved after each step, so an interrupted run can continue."""

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class Limits(BaseModel):
    """The [limits] section of config.toml."""

    model_config = ConfigDict(extra="forbid")

    research_rounds: int
    ideas: int
    rewrites: int
    manager_steps: int
    tool_calls: int
    final_posts: int
    pass_score: int
    parallel: int


class Source(BaseModel):
    """A search result, saved as it was found. Facts in posts are checked against these."""

    id: str
    title: str
    url: str
    date: str | None  # YYYY-MM-DD, or None if the page gave no date
    text: str


class Trend(BaseModel):
    id: str
    title: str
    summary: str
    why_it_matters: str
    source_ids: list[str]


class Idea(BaseModel):
    id: str
    title: str
    angle: str
    reader_problem: str
    trend_ids: list[str]


class Scores(BaseModel):
    first_line: int = Field(ge=0, le=25)
    brand_voice: int = Field(ge=0, le=25)
    usefulness: int = Field(ge=0, le=25)
    trend_link: int = Field(ge=0, le=15)
    clear_and_human: int = Field(ge=0, le=10)

    @property
    def total(self) -> int:
        return sum(self.model_dump().values())


class VersionReview(BaseModel):
    fact_problems: list[str] = Field(
        description="Each claim that no source or brand fact supports. Empty if every fact is supported."
    )
    scores: Scores
    comment: str = Field(description="One or two sentences: the main strength and the main weakness.")


class Version(BaseModel):
    text: str
    review: VersionReview | None = None

    def passes(self, pass_score: int) -> bool:
        return bool(self.review and not self.review.fact_problems and self.review.scores.total >= pass_score)


class Round(BaseModel):
    """The versions written together. Round 1 is the first draft; each rewrite adds a round."""

    versions: list[Version]
    feedback: str = ""

    @property
    def reviewed(self) -> bool:
        return all(version.review for version in self.versions)


class Design(BaseModel):
    """The image of a final post. `url` is set once Canva has made it."""

    headline: str
    brief: str
    id: str = ""
    url: str = ""
    width: int = 0
    height: int = 0
    error: str = ""


class Post(BaseModel):
    """One idea and everything made for it."""

    idea: Idea
    rounds: list[Round] = []
    failed: str = ""
    design: Design | None = None

    def best(self, pass_score: int) -> Version | None:
        """The highest score, but a version that passes always beats one that does not."""
        reviewed = [version for round in self.rounds for version in round.versions if version.review]
        return max(reviewed, key=lambda v: (v.passes(pass_score), v.review.scores.total), default=None)

    def approved(self, pass_score: int) -> bool:
        best = self.best(pass_score)
        return bool(best and best.passes(pass_score))

    def status(self, pass_score: int) -> str:
        if self.approved(pass_score):
            return "approved"
        if self.failed:
            return f"failed: {self.failed}"
        if not self.rounds:
            return "not written"
        return "rejected" if self.rounds[-1].reviewed else "waiting for review"


class State(BaseModel):
    brand: str
    topic: str = ""
    research_rounds: int = 0
    sources: list[Source] = []
    trends: list[Trend] = []
    posts: list[Post] = []
    reason: str = ""  # Why there are fewer posts than wanted
    finals: list[str] = []  # Idea IDs, best first
    finished: bool = False

    def post(self, idea_id: str) -> Post | None:
        return next((post for post in self.posts if post.idea.id == idea_id), None)

    def approved(self, pass_score: int) -> list[Post]:
        return [post for post in self.posts if post.approved(pass_score)]

    def sources_of(self, idea: Idea) -> list[Source]:
        wanted = {source for trend in self.trends if trend.id in idea.trend_ids for source in trend.source_ids}
        return [source for source in self.sources if source.id in wanted]

    def save(self, path: Path) -> None:
        """Write to a second file first, so a crash never leaves half a file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        os.replace(temporary, path)

    @classmethod
    def load(cls, path: Path) -> "State":
        return cls.model_validate_json(path.read_text(encoding="utf-8"))
