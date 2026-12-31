from datetime import date

from agents.editor import missing_numbers
from core.config import ROOT
from core.report import slug
from core.search import read_date
from core.skills import load_skill


def test_missing_numbers_finds_only_unsupported_ones():
    evidence = "A survey of 1,212 firms in 2026: 41% stalled, 12.4 points more."
    assert missing_numbers("In 2026, 41% of 1212 firms, up 12.4.", evidence) == []
    assert missing_numbers("60% of 1,212 firms", evidence) == ["60"]
    assert missing_numbers("1. Pick a task\n2) Measure it", evidence) == []


def test_dates_in_both_formats():
    assert read_date("Wed, 30 Dec 2026 10:00:00 GMT") == date(2026, 12, 30)
    assert read_date("2026-12-30T10:00:00Z") == date(2026, 12, 30)
    assert read_date("2026-12-30") == date(2026, 12, 30)
    assert read_date("yesterday") is None and read_date(None) is None


def test_slugs_are_safe_folder_names():
    assert slug("Why AI pilots stall: 3 / signs?") == "why-ai-pilots-stall-3-signs"
    assert slug("???") == "post"
    assert len(slug("word " * 40)) <= 50


def test_every_skill_loads():
    names = [path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")]
    assert len(names) == 5
    assert all(load_skill(name).startswith("# ") for name in names)
