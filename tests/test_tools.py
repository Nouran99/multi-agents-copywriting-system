import asyncio
from typing import Annotated, Literal

import pytest
from pydantic import BaseModel, Field

from core.tools import Toolbox, ToolError, tool


class Idea(BaseModel):
    title: str


@tool
async def save_idea(
    idea: Idea,
    score: Annotated[int, Field(ge=0, le=100, description="Out of 100")],
    kind: Literal["news", "opinion"] = "news",
) -> dict:
    """Save one idea."""
    return {"title": idea.title, "score": score, "kind": kind, "arabic": "فكرة"}


@tool
async def broken_service() -> str:
    """Always fails."""
    raise ToolError("The service is down.")


@tool
async def has_a_bug() -> str:
    """Raises something unexpected."""
    raise KeyError("oops")


def call(name, arguments):
    return asyncio.run(Toolbox([save_idea, broken_service, has_a_bug]).call(name, arguments))


def test_schema_comes_from_the_function():
    function = Toolbox([save_idea]).schemas()[0]["function"]
    assert function["name"] == "save_idea"
    assert function["description"] == "Save one idea."
    assert function["parameters"]["required"] == ["idea", "score"]
    assert function["parameters"]["properties"]["score"]["description"] == "Out of 100"
    assert function["parameters"]["properties"]["kind"]["enum"] == ["news", "opinion"]


def test_arguments_arrive_as_checked_objects_and_defaults_apply():
    answer = call("save_idea", '{"idea": {"title": "A"}, "score": 80}')
    assert answer == '{"title": "A", "score": 80, "kind": "news", "arabic": "فكرة"}'


@pytest.mark.parametrize(
    "name, arguments, expected",
    [
        ("save_idea", '{"idea": {"title": "A"}, "score": 101}', "score: Input should be less than or equal to 100"),
        ("save_idea", '{"idea": {}, "score": 5}', "idea.title: Field required"),
        ("save_idea", '{"idea": {"title": "A"}, "score": 5, "extra": 1}', "extra: Extra inputs are not permitted"),
        ("save_idea", '{"idea": ', "Invalid JSON"),
        ("delete_all", "{}", "no tool named delete_all. Available: save_idea"),
        ("broken_service", "", "The service is down."),
    ],
)
def test_expected_failures_become_text_for_the_model(name, arguments, expected):
    answer = call(name, arguments)
    assert answer.startswith("ERROR: ")
    assert expected in answer


def test_bugs_are_not_hidden():
    with pytest.raises(KeyError):
        call("has_a_bug", "{}")


def test_two_tools_cannot_share_a_name():
    with pytest.raises(ValueError, match="save_idea"):
        Toolbox([save_idea, save_idea])


def test_a_method_can_be_a_tool():
    class Archive:
        name = "archive-1"

        async def lookup(self, word: str) -> str:
            """Look up a word."""
            return f"{self.name}: {word}"

    box = Toolbox([tool(Archive().lookup)])
    assert asyncio.run(box.call("lookup", '{"word": "AI"}')) == "archive-1: AI"
