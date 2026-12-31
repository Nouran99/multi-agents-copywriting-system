"""Whole runs, with fake models and a fake Tavily. The Manager is scripted; the limits are real."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from mcp import Client

import main
from agents.manager import make_posts
from core.brand import load_brand
from core.config import ConfigError, load_config
from core.run import Run, RunStopped, new_folder, unfinished_run
from core.state import Limits, State
from tests.fakes import FakeModels, calls, fake_tavily, says

AGENTS = ("manager", "researcher", "strategist", "copywriter", "editor")
TODAY = datetime.now(UTC)
PAGE = {
    "url": "https://news.test/pilots",
    "title": "Pilots stall",
    "content": "A survey of 212 firms found that 41% of AI pilots never reach production.",
    "published_date": TODAY.strftime("%a, %d %b %Y %H:%M:%S GMT"),
}
OLD_PAGE = PAGE | {
    "url": "https://news.test/old",
    "published_date": (TODAY - timedelta(days=30)).strftime("%a, %d %b %Y %H:%M:%S GMT"),
}
GOOD = {"first_line": 20, "brand_voice": 20, "usefulness": 20, "trend_link": 12, "clear_and_human": 8}
WEAK = GOOD | {"first_line": 5}


def finish(**result) -> dict:
    return calls(("finish", result))


def review(scores: dict = GOOD, problems: tuple = ()) -> dict:
    one = {"fact_problems": list(problems), "scores": scores, "comment": "Clear point."}
    return finish(reviews=[one, one], feedback="Sharpen the first line.")


def researcher(body: dict) -> dict:
    if body["messages"][-1]["role"] == "user":
        return calls(("search_web", {"query": "AI pilots"}))
    trend = {"title": "Pilots stall", "summary": "41% never ship.", "why_it_matters": "They have one."}
    return finish(trends=[trend | {"source_ids": ["S1"]}])


def strategist(body: dict) -> dict:
    count = int(body["messages"][1]["content"].split()[3])
    idea = {"angle": "Measure first.", "reader_problem": "No baseline.", "trend_ids": ["T1"]}
    return finish(ideas=[idea | {"title": f"Idea: {number}?"} for number in range(count)])


def ids(count: int) -> dict:
    return {"idea_ids": [f"I{number}" for number in range(1, count + 1)]}


START = calls(("research", {"focus": "pilots"}))


@pytest.fixture
def brand(tmp_path):
    folder = tmp_path / "brands" / "acme"
    (folder / "examples").mkdir(parents=True)
    (folder / "brand.md").write_text("# Acme\n<!-- help text -->\nWe have 3 years of experience.")
    (folder / "examples" / "1.md").write_text("Start small.")
    return load_brand("acme", tmp_path / "brands")


def models(**replies) -> FakeModels:
    usual = {
        "researcher": researcher,
        "strategist": strategist,
        "copywriter": lambda body: finish(versions=["41% of pilots stall.", "Why do pilots stall?"]),
        "editor": lambda body: review(),
    }
    return FakeModels(**usual | replies)


@asynccontextmanager
async def running(brand, tmp_path, fake: FakeModels, state: State | None = None, pages=(PAGE, OLD_PAGE)):
    async with fake.client() as llm, Client(fake_tavily(list(pages))) as tavily:
        folder = new_folder("acme", datetime(2026, 12, 31, 15, 30), tmp_path / "runs")
        limits = Limits(**load_config()["limits"])
        yield Run(
            folder, brand, state or State(brand="acme", topic="pilots"), {a: a for a in AGENTS}, limits, llm, tavily
        )


def go(brand, tmp_path, fake: FakeModels, **options) -> Run:
    async def run_it() -> Run:
        async with running(brand, tmp_path, fake, **options) as run:
            await make_posts(run)
            main.finish(run)
            return run

    return asyncio.run(run_it())


def tool_answers(fake: FakeModels, model: str = "manager") -> list[str]:
    last = [body for body in fake.requests if body["model"] == model][-1]
    return [item["content"] for item in last["messages"] if item["role"] == "tool"]


def test_a_full_run_writes_five_posts(brand, tmp_path):
    fake = models(
        manager=[
            START,
            calls(("create_ideas", {"count": 5})),
            calls(("write", ids(5))),
            calls(("review", ids(5))),
            finish(),
        ]
    )
    run = go(brand, tmp_path, fake)

    assert run.folder.name == "2026-12-31_15-30"
    posts = sorted((run.folder / "final").glob("*/post.md"))
    assert [path.parent.name for path in posts] == [f"0{n + 1}-idea-{n}" for n in range(5)]
    assert posts[0].read_text() == "41% of pilots stall.\n"
    summary = (run.folder / "summary.md").read_text()
    assert "80/100" in summary and "https://news.test/pilots" in summary
    assert "Why do pilots stall?" in (run.folder / "work" / "notes.md").read_text()
    assert len(brand.past_ideas()) == 5
    assert run.state.finished


def test_old_pages_are_dropped_and_the_writer_gets_the_sources(brand, tmp_path):
    fake = models(manager=[START, calls(("create_ideas", {"count": 1})), calls(("write", ids(1))), finish(reason="x")])
    run = go(brand, tmp_path, fake)
    assert [source.url for source in run.state.sources] == [PAGE["url"]]
    assert run.state.sources[0].date == TODAY.date().isoformat()
    copywriter = next(body for body in fake.requests if body["model"] == "copywriter")
    assert "212 firms" in copywriter["messages"][1]["content"]
    assert "Start small." in copywriter["messages"][0]["content"]
    assert "help text" not in copywriter["messages"][0]["content"]


def test_a_rejected_post_is_rewritten_with_the_feedback_and_then_passes(brand, tmp_path):
    fake = models(
        manager=[
            START,
            calls(("create_ideas", {"count": 1})),
            calls(("write", ids(1))),
            calls(("review", ids(1))),
            calls(("write", ids(1))),
            calls(("review", ids(1))),
            finish(reason="One good idea."),
        ],
        editor=[review(WEAK), review()],
    )
    run = go(brand, tmp_path, fake)
    assert run.state.finals == ["I1"]
    rewrite = [body for body in fake.requests if body["model"] == "copywriter"][-1]
    assert "Sharpen the first line." in rewrite["messages"][1]["content"]
    assert '"status": "rejected"' in tool_answers(fake)[3]
    assert "One good idea." in (run.folder / "summary.md").read_text()


def test_a_fact_problem_rejects_a_post_with_a_high_score(brand, tmp_path):
    fake = models(
        manager=[
            START,
            calls(("create_ideas", {"count": 1})),
            calls(("write", ids(1))),
            calls(("review", ids(1))),
            finish(reason="Facts."),
        ],
        editor=lambda body: review(problems=("'60%' is not in the source",)),
    )
    run = go(brand, tmp_path, fake)
    assert run.state.finals == []
    assert "'60%' is not in the source" in (run.folder / "summary.md").read_text()
    assert brand.past_ideas() == []


def test_python_keeps_the_limits_whatever_the_manager_asks(brand, tmp_path):
    rewrite = [calls(("write", ids(1))), calls(("review", ids(1)))]
    fake = models(
        manager=[
            calls(("create_ideas", {"count": 3})),  # No trends yet
            START,
            START,
            START,  # Third round
            calls(("create_ideas", {"count": 50})),
            calls(("create_ideas", {"count": 1})),  # No room
            calls(("review", ids(1))),  # Nothing written
            *rewrite,
            *rewrite,
            *rewrite,
            calls(("write", {"idea_ids": ["I1", "I99"]})),  # No rewrites left, unknown idea
            finish(),  # No reason
            finish(reason="Weak trends."),
        ],
        editor=lambda body: review(WEAK),
    )
    run = go(brand, tmp_path, fake)
    answers = tool_answers(fake)
    assert "Research first" in answers[0]
    assert "No research rounds left" in answers[3]
    assert len(run.state.posts) == 10
    assert "No ideas left" in answers[5]
    assert "Nothing is written yet" in answers[6]
    assert len(run.state.posts[0].rounds) == 3
    assert "No rewrites left" in answers[13] and "does not exist" in answers[13]
    assert "why there are fewer" in answers[14]


def test_the_editor_chooses_when_more_than_five_pass(brand, tmp_path):
    chosen = ["I7", "I2", "I3", "I4", "I5"]

    def editor(body: dict) -> dict:
        return finish(idea_ids=chosen) if "Choose the best" in body["messages"][1]["content"] else review()

    fake = models(
        manager=[
            START,
            calls(("create_ideas", {"count": 7})),
            calls(("write", ids(7))),
            calls(("review", ids(7))),
            finish(),
        ],
        editor=editor,
    )
    assert go(brand, tmp_path, fake).state.finals == chosen


def test_one_failed_post_does_not_stop_the_others(brand, tmp_path):
    def copywriter(body: dict) -> dict:
        broken = "Idea: 1?" in body["messages"][1]["content"]
        return says("no") if broken else finish(versions=["One.", "Two."])

    fake = models(
        manager=[
            START,
            calls(("create_ideas", {"count": 3})),
            calls(("write", ids(3))),
            calls(("review", ids(3))),
            finish(reason="One failed."),
        ],
        copywriter=copywriter,
    )
    run = go(brand, tmp_path, fake)
    assert sorted(run.state.finals) == ["I1", "I3"]
    assert "Writing I2 failed 3 times" in run.state.posts[1].failed


def test_the_run_stops_when_all_writing_fails_and_can_be_resumed(brand, tmp_path):
    first = models(
        manager=[START, calls(("create_ideas", {"count": 2})), calls(("write", ids(2)))],
        copywriter=lambda body: says("no"),
    )
    with pytest.raises(BaseException) as caught:
        go(brand, tmp_path, first)
    assert [type(error) for error in main.causes(caught.value)] == [RunStopped]

    folder, state = unfinished_run("acme", tmp_path / "runs")
    assert len(state.posts) == 2 and not state.posts[0].failed
    second = models(manager=[calls(("write", ids(2))), calls(("review", ids(2))), finish(reason="Two ideas.")])
    run = go(brand, tmp_path, second, state=state)
    assert len(run.state.finals) == 2
    assert not [body for body in second.requests if body["model"] in ("researcher", "strategist")]
    assert '"status": "not written"' in second.requests[0]["messages"][1]["content"]


def test_a_broken_search_stops_the_run_with_the_real_reason(brand, tmp_path):
    def broken(body: dict) -> dict:
        if body["messages"][-1]["role"] == "user":
            return calls(("search_web", {"query": "broken"}))
        return finish(trends=[])

    with pytest.raises(BaseException) as caught:
        go(brand, tmp_path, models(manager=[START], researcher=broken))
    assert "Invalid API key" in str(main.causes(caught.value)[0])


def test_a_trend_must_use_a_source_that_was_found(brand, tmp_path):
    invented = finish(trends=[{"title": "a", "summary": "b", "why_it_matters": "c", "source_ids": ["S9"]}])
    search = calls(("search_web", {"query": "AI pilots"}))
    fake = models(manager=[START, finish(reason="None.")], researcher=[search, invented, finish(trends=[])])
    assert go(brand, tmp_path, fake).state.trends == []
    assert "not in your results: S9" in tool_answers(fake, "researcher")[-1]


def test_past_ideas_reach_the_strategist(brand, tmp_path):
    (brand.folder / "past_ideas.jsonl").write_text(json.dumps({"title": "Old", "angle": "Used before"}) + "\n")
    fake = models(manager=[START, calls(("create_ideas", {"count": 1})), finish(reason="x")])
    go(brand, tmp_path, fake)
    request = next(body for body in fake.requests if body["model"] == "strategist")
    assert "Used before" in request["messages"][1]["content"]


def test_an_unknown_brand_lists_the_real_ones(brand):
    with pytest.raises(ConfigError, match="Available: acme"):
        load_brand("../acme", brand.folder.parent)
