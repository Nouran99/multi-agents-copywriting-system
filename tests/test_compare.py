"""The model comparison, with fake models."""

import asyncio

import pytest

import compare
from core.brand import Brand
from core.config import ConfigError, load_config
from core.run import Run, run_with_ideas
from core.state import Idea, Limits, Post, Round, Source, State, Trend, Version
from tests.fakes import FakeModels, calls, says

MODELS = ["kimi", "glm", "minimax"]


def writer(text: str):
    return lambda body: calls(("finish", {"versions": [text, "Second version."]}))


def make_run(tmp_path, llm) -> Run:
    ideas = [
        Idea(id=f"I{number}", title=f"Title {number}", angle="a", reader_problem="b", trend_ids=["T1"])
        for number in range(1, 4)
    ]
    state = State(
        brand="acme",
        sources=[Source(id="S1", title="Survey", url="https://news.test/99", date=None, text="41% stall.")],
        trends=[Trend(id="T1", title="t", summary="s", why_it_matters="w", source_ids=["S1"])],
        posts=[Post(idea=idea, rounds=[Round(versions=[Version(text="EARLIER DRAFT")])]) for idea in ideas],
    )
    brand = Brand("acme", tmp_path, "We have 3 years.", "Example.")
    return Run(tmp_path, brand, state, {"copywriter": "x"}, Limits(**load_config()["limits"]), llm)


def go(tmp_path, fake: FakeModels, count: int = 3) -> compare.Comparison:
    async def run_it():
        async with fake.client() as llm:
            return await compare.compare(make_run(tmp_path, llm), MODELS, count)

    return asyncio.run(run_it())


def fakes(**replies) -> FakeModels:
    return FakeModels(**{"kimi": writer("Kimi 41%"), "glm": writer("Glm 99%"), "minimax": writer("Mini")} | replies)


def test_every_model_gets_the_same_request_and_no_earlier_draft(tmp_path):
    fake = fakes()
    go(tmp_path, fake)
    by_model = {name: [body["messages"][:2] for body in fake.requests if body["model"] == name] for name in MODELS}
    assert by_model["kimi"] == by_model["glm"] == by_model["minimax"]
    assert len(by_model["kimi"]) == 3
    assert "EARLIER DRAFT" not in str(fake.requests)


def test_the_page_you_read_does_not_name_the_models(tmp_path):
    page = compare.blind_page(go(tmp_path, fakes(kimi=writer("One"), glm=writer("Two"), minimax=writer("Three"))))
    assert not any(name in page.lower() for name in MODELS)
    assert all(text in page for text in ("One", "Two", "Three", "## 3C"))


def test_choices_are_counted_for_the_right_model(tmp_path):
    comparison = go(tmp_path, fakes())
    answers = []
    for brief in comparison.briefs[:2]:
        position = [entry.model for entry in brief.entries].index("glm")
        answers.append(compare.LETTERS[position].lower())
    typed = iter(["x", *answers, "none"])  # A wrong letter is asked again.
    compare.pick(comparison, lambda question: next(typed))
    assert [brief.choice for brief in comparison.briefs] == ["glm", "glm", "none"]
    page = compare.result_page(comparison, editor="glm")
    assert "| glm | 2 | 3 |" in page  # Chosen twice, and "99" is in no source
    assert "| kimi | 0 | 0 |" in page
    assert 'copywriter = "glm"' in page and "marks its own work" in page
    assert "marks its own work" not in compare.result_page(comparison, editor="kimi")


def test_a_model_that_fails_is_reported_and_the_others_continue(tmp_path):
    comparison = go(tmp_path, fakes(minimax=lambda body: says("no")))
    assert [len(brief.entries) for brief in comparison.briefs] == [2, 2, 2]
    assert len(comparison.stats["minimax"].failures) == 3


def test_nothing_to_compare_when_one_model_is_left(tmp_path):
    fake = fakes(glm=lambda body: says("no"), minimax=lambda body: says("no"))
    assert go(tmp_path, fake).briefs == []


def test_a_tie_gives_no_winner(tmp_path):
    comparison = go(tmp_path, fakes(), count=2)
    comparison.briefs[0].choice, comparison.briefs[1].choice = "kimi", "glm"
    assert "tie between kimi and glm" in compare.advice(comparison, editor="glm")


def test_it_needs_a_run_with_ideas(tmp_path):
    State(brand="acme").save(tmp_path / "acme" / "2026-12-31_10-00" / "work" / "state.json")
    with pytest.raises(ConfigError, match="Run main.py first"):
        run_with_ideas("acme", tmp_path)
