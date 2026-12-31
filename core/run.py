"""What the agents share during one run."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from mcp import Client

from core.brand import Brand
from core.config import ROOT, ConfigError
from core.llm import LLM
from core.state import Limits, Post, State

RUNS = ROOT / "runs"
STATE_FILE = Path("work") / "state.json"


class RunStopped(Exception):
    """The run cannot go on. Finished steps are saved, so it can be resumed."""


@dataclass
class Run:
    folder: Path
    brand: Brand
    state: State
    models: dict[str, str]
    limits: Limits
    llm: LLM
    tavily: Client | None = None  # Only the Researcher needs it

    def save(self) -> None:
        self.state.save(self.folder / STATE_FILE)

    def image(self, post: Post) -> Path:
        return self.folder / "work" / "images" / f"{post.idea.id}.png"


def new_folder(brand: str, now: datetime, runs: Path = RUNS, prefix: str = "") -> Path:
    name = prefix + now.strftime("%Y-%m-%d_%H-%M")
    folder, number = runs / brand / name, 1
    while folder.exists():
        number += 1
        folder = runs / brand / f"{name}_{number}"
    folder.mkdir(parents=True)
    return folder


def unfinished_run(brand: str, runs: Path = RUNS) -> tuple[Path, State]:
    """Find the latest run of a brand that did not finish, ready to continue."""
    for folder, state in _saved_runs(brand, runs):
        if not state.finished:
            for post in state.posts:
                post.failed = ""  # Give failed steps another chance.
            return folder, state
    raise ConfigError(f"There is no unfinished run for {brand}.")


def finished_run(brand: str, runs: Path = RUNS) -> tuple[Path, State]:
    """Find the latest finished run of a brand that has posts."""
    for folder, state in _saved_runs(brand, runs):
        if state.finished and state.finals:
            return folder, state
    raise ConfigError(f"There is no finished run with posts for {brand}.")


def run_with_ideas(brand: str, runs: Path = RUNS) -> tuple[Path, State]:
    """Find the latest run of a brand that has ideas, finished or not."""
    for folder, state in _saved_runs(brand, runs):
        if state.posts:
            return folder, state
    raise ConfigError(f"There is no run with ideas for {brand}. Run main.py first.")


def _saved_runs(brand: str, runs: Path) -> Iterator[tuple[Path, State]]:
    """Newest first."""
    for path in sorted((runs / brand).glob(f"*/{STATE_FILE.as_posix()}"), reverse=True):
        yield path.parent.parent, State.load(path)
