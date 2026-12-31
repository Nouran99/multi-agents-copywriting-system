"""Loads SKILL.md files, which hold the know-how added to an agent's instructions."""

from core.config import ROOT


def load_skill(name: str) -> str:
    text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    _, _, body = text.split("---\n", 2)  # The header is for people and other tools.
    return body.strip()
