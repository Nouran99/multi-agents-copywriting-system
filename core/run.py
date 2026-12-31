"""What the agents share during one run."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from mcp import Client

from core.brand import Brand
from core.config import ROOT, ConfigError
from core.llm import LLM
from core.state import Limits, State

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
    tavily: Client

    def save(self) -> None:
        self.state.save(self.folder / STATE_FILE)


def new_folder(brand: str, now: datetime, runs: Path = RUNS) -> Path:
    name = now.strftime("%Y-%m-%d_%H-%M")
    folder, number = runs / brand / name, 1
    while folder.exists():
        number += 1
        folder = runs / brand / f"{name}_{number}"
    folder.mkdir(parents=True)
    return folder


def unfinished_run(brand: str, runs: Path = RUNS) -> tuple[Path, State]:
    """Find the latest run of a brand that did not finish, ready to continue."""
    for path in sorted((runs / brand).glob(f"*/{STATE_FILE.as_posix()}"), reverse=True):
        state = State.load(path)
        if not state.finished:
            for post in state.posts:
                post.failed = ""  # Give failed steps another chance.
            return path.parent.parent, state
    raise ConfigError(f"There is no unfinished run for {brand}.")
