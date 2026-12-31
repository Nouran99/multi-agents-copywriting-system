"""Reads a brand folder, and remembers which ideas were already used for it."""

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from core.config import ROOT, ConfigError
from core.state import Idea

BRANDS = ROOT / "brands"
HISTORY = "past_ideas.jsonl"
REMEMBER = 50  # The most recent ideas shown to the Strategist


@dataclass(frozen=True)
class Brand:
    name: str
    folder: Path
    guide: str
    examples: str

    @property
    def design_guide(self) -> str:
        path = self.folder / "design.md"
        return path.read_text(encoding="utf-8").strip() if path.exists() else ""

    def past_ideas(self) -> list[dict]:
        path = self.folder / HISTORY
        if not path.exists():
            return []
        lines = path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()][-REMEMBER:]

    def remember(self, ideas: list[Idea]) -> None:
        with open(self.folder / HISTORY, "a", encoding="utf-8") as file:
            for idea in ideas:
                entry = {"date": date.today().isoformat(), "title": idea.title, "angle": idea.angle}
                file.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_brand(name: str, brands: Path = BRANDS) -> Brand:
    available = sorted(path.parent.name for path in brands.glob("[!_]*/brand.md"))
    if name not in available:
        raise ConfigError(
            f"There is no brand named {name}. Available: {', '.join(available) or 'none'}. "
            f"Each brand needs its own folder with a brand.md file in {brands}"
        )
    folder = brands / name
    # Comments in the template are help for the person filling it in, not brand facts.
    guide = re.sub(r"<!--.*?-->", "", (folder / "brand.md").read_text(encoding="utf-8"), flags=re.DOTALL)
    examples = [
        path.read_text(encoding="utf-8").strip()
        for path in sorted((folder / "examples").glob("*.md"))
        if path.name != "README.md"
    ]
    return Brand(name, folder, guide.strip(), "\n\n---\n\n".join(examples) or "No examples were given.")
