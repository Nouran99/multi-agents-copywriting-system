"""The design step, with a fake Canva. The main worry is spending Canva allowance twice."""

import asyncio
import json
import sys

import httpx
import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer

import main
from core import canva
from core.brand import Brand
from core.config import ConfigError, load_config
from core.run import finished_run, unfinished_run
from core.state import Idea, Post, Round, Scores, State, Version, VersionReview
from tests.fakes import FakeModels, calls
from tests.test_canva import PNG

DIRECTION = "Off-white #F8F7F4 background, near-black serif headline, one thin burgundy rule."
SCORES = {"first_line": 20, "brand_voice": 20, "usefulness": 20, "trend_link": 12, "clear_and_human": 8}


def plan(headline="Measure one thing first", emphasis="one thing") -> dict:
    return calls(("finish", {"headline": headline, "emphasis": emphasis, "direction": DIRECTION}))


class FakeCanva:
    """Creates a design at once. A brief with REFUSE in it fails, like an empty allowance."""

    def __init__(self):
        self.briefs: list[str] = []
        self.server = MCPServer("canva")

        @self.server.tool(name="create-design")
        def create(brief: str, user_intent: str) -> dict:
            self.briefs.append(brief)
            number = len(self.briefs)
            if "REFUSE" in brief:
                return {"job_id": f"job_{number}", "status": "failed", "failure": {"message": "No AI allowance left"}}
            design = {"id": f"D{number}", "url": f"https://canva.test/{number}"}
            return {"job_id": f"job_{number}", "status": "completed", "design": design}

        @self.server.tool(name="export-design")
        def export(design_id: str, format: dict, user_intent: str) -> dict:
            return {"job": {"urls": [f"https://export.test/{design_id}.png"]}}


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A finished run with two final posts, and every service replaced by a fake."""
    review = VersionReview(fact_problems=[], scores=Scores(**SCORES), comment="Good.")
    posts = [
        Post(
            idea=Idea(id=f"I{number}", title=f"Post {number}", angle="a", reader_problem="b", trend_ids=[]),
            rounds=[
                Round(versions=[Version(text=f"Measure one thing first. 41% stall. Post {number}", review=review)])
            ],
        )
        for number in (1, 2)
    ]
    state = State(brand="acme", posts=posts, finals=["I2", "I1"], finished=True)
    folder = tmp_path / "runs" / "acme" / "2026-12-31_15-30"
    fake = FakeCanva()
    monkeypatch.setenv("OPENCODE_API_KEY", "key")
    monkeypatch.setattr(main, "canva_client", lambda config: Client(fake.server))
    # Every download works, while the fake model API keeps its own transport.
    real, network = httpx.AsyncClient, {"status": 200}
    transport = httpx.MockTransport(lambda request: httpx.Response(network["status"], content=PNG))
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real(**{**kw, "transport": kw.get("transport") or transport})
    )

    def go(designer, designs=5) -> State:
        models = FakeModels(**{load_config()["models"]["designer"]: designer})
        monkeypatch.setattr(main, "LLM", lambda **options: models.client())
        asyncio.run(main.start(load_config(), Brand("acme", tmp_path, "Guide.", "Example."), state, folder, designs))
        go.requests = models.requests
        return state

    go.canva, go.folder, go.state, go.network = fake, folder, state, network
    return go


def test_each_final_post_gets_one_image_in_its_folder(project, design_counter):
    project(lambda body: plan())
    folders = sorted((project.folder / "final").iterdir())
    assert [folder.name for folder in folders] == ["01-post-2", "02-post-1"]
    for folder in folders:
        assert {path.name for path in folder.iterdir()} == {"post.md", "design.png", "canva_link.txt"}
    assert (folders[0] / "canva_link.txt").read_text() == "https://canva.test/1\n"
    brief = project.canva.briefs[0]
    assert '"Measure one thing first"' in brief and "1:1" in brief and "#F8F7F4" in brief
    assert "https://canva.test/1" in (project.folder / "summary.md").read_text()
    assert list(json.loads(design_counter.read_text()).values()) == [2]


def test_a_second_command_only_makes_what_is_missing(project):
    project(lambda body: plan(), designs=1)
    assert len(project.canva.briefs) == 1
    project(lambda body: plan())
    assert len(project.canva.briefs) == 2
    project(lambda body: plan())
    assert len(project.canva.briefs) == 2


def test_a_failed_download_never_pays_for_the_design_again(project):
    project.network["status"] = 500
    state = project(lambda body: plan(), designs=1)
    assert state.post("I2").design.url and "HTTP 500" in state.post("I2").design.error
    assert "Problem:" in (project.folder / "summary.md").read_text()
    project.network["status"] = 200
    project([], designs=1)  # The Designer is not asked again either.
    assert len(project.canva.briefs) == 1
    assert (project.folder / "final" / "01-post-2" / "design.png").exists()
    assert state.post("I2").design.error == ""


def test_canva_is_asked_once_when_it_refuses_and_the_next_post_continues(project):
    replies = [plan("REFUSE this", ""), plan()]
    state = project(replies)
    assert len(project.canva.briefs) == 2
    assert "No AI allowance left" in state.post("I2").design.error
    assert state.post("I1").design.url
    assert (project.folder / "final" / "01-post-2" / "post.md").exists()


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (plan("one two three four five six seven eight nine", ""), "9 words"),
        (plan("60% of pilots stall", ""), "not in the post: 60"),
        (plan("Measure first", "one thing"), "copied exactly"),
    ],
)
def test_a_bad_plan_is_corrected_before_canva_is_asked(project, bad, reason):
    project([bad, plan("41% of pilots stall", "41%")], designs=1)
    assert reason in project.requests[1]["messages"][-1]["content"]
    assert len(project.canva.briefs) == 1


def test_an_image_that_is_not_square_is_reported(project, monkeypatch):
    monkeypatch.setattr(canva, "png_size", lambda data: (1200, 627))
    project(lambda body: plan(), designs=1)
    assert "not square (1200x627)" in (project.folder / "summary.md").read_text()


def test_no_canva_connection_without_designs(project, monkeypatch):
    monkeypatch.setattr(main, "canva_client", lambda config: pytest.fail("Canva was opened"))
    project([], designs=0)


def test_a_warning_when_the_month_is_nearly_used(project, design_counter, caplog):
    design_counter.write_text(json.dumps({canva._month(): 19, "2020-01": 500}))
    project(lambda body: plan(), designs=1)
    assert "Canva may refuse" not in caplog.text
    project(lambda body: plan(), designs=1)
    assert "made 20 designs this month" in caplog.text


def test_add_designs_uses_the_latest_finished_run(tmp_path):
    for name, finished in (("2026-12-30_10-00", True), ("2026-12-31_10-00", False)):
        state = State(brand="acme", topic=name, finals=["I1"], finished=finished)
        state.save(tmp_path / "acme" / name / "work" / "state.json")
    assert finished_run("acme", tmp_path)[1].topic == "2026-12-30_10-00"
    assert unfinished_run("acme", tmp_path)[1].topic == "2026-12-31_10-00"
    with pytest.raises(ConfigError):
        finished_run("other", tmp_path)


@pytest.mark.parametrize(
    "options",
    [
        ["--resume", "--topic", "x"],
        ["--add-designs", "--no-design"],
        ["--designs", "2", "--no-design"],
        ["--designs", "0"],
        ["--resume", "--add-designs"],
    ],
)
def test_options_that_do_not_go_together(monkeypatch, options):
    monkeypatch.setattr(sys, "argv", ["main.py", "--brand", "acme", *options])
    with pytest.raises(SystemExit):
        main.read_arguments()
