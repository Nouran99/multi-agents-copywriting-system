import asyncio

import pytest
from pydantic import BaseModel

from core.agent import Agent, AgentError
from core.tools import ToolError, tool
from tests.fakes import FakeModels, calls, says


class Report(BaseModel):
    facts: list[str]


DONE = calls(("finish", {"facts": ["a"]}))


def search_tool(log=None, fail=False):
    @tool
    async def search(query: str) -> str:
        """Search the web."""
        if log is not None:
            log.append(query)
        if fail:
            raise ToolError("Search is down.")
        return f"found {query}"

    return search


def run(models, task="Do it", **options):
    settings = {"name": "worker", "model": "small", "instructions": "Be useful.", "result": Report, **options}

    async def go():
        async with models.client() as llm:
            return await Agent(**settings).run(llm, task)

    return asyncio.run(go())


def last_message(models):
    return models.requests[-1]["messages"][-1]["content"]


def test_uses_a_tool_then_finishes_with_checked_data():
    models = FakeModels(small=[calls(("search", {"query": "AI"})), DONE])
    assert run(models, "Find facts", tools=[search_tool()]) == Report(facts=["a"])

    first, second = models.requests
    assert [item["role"] for item in first["messages"]] == ["system", "user"]
    assert "Be useful." in first["messages"][0]["content"]
    assert [item["function"]["name"] for item in first["tools"]] == ["search", "finish"]
    assert second["messages"][-1] == {"role": "tool", "tool_call_id": "call_0", "content": "found AI"}
    assert len(set(models.sessions)) == 1


def test_reasoning_is_sent_back_unchanged():
    """Some models need their earlier thinking to continue after a tool call."""
    thinking = {**calls(("search", {"query": "AI"})), "reasoning_content": "I should search."}
    models = FakeModels(small=[thinking, DONE])
    run(models, tools=[search_tool()])
    assert models.requests[1]["messages"][2] == thinking


def test_a_failing_tool_does_not_stop_the_agent():
    models = FakeModels(small=[calls(("search", {"query": "AI"})), DONE])
    assert run(models, tools=[search_tool(fail=True)]).facts == ["a"]
    assert last_message(models) == "ERROR: Search is down."


def test_the_tool_limit_holds_even_inside_one_reply():
    used = []
    three = calls(*[("search", {"query": str(number)}) for number in range(3)])
    models = FakeModels(small=[three, DONE])
    run(models, tools=[search_tool(used)], max_tool_calls=2)
    assert used == ["0", "1"]
    assert "No tool calls left" in last_message(models)


def test_an_agent_that_never_finishes_is_stopped():
    used = []
    models = FakeModels(small=[calls(("search", {"query": "again"})) for _ in range(50)])
    with pytest.raises(AgentError, match="worker did not finish.*No tool calls left"):
        run(models, tools=[search_tool(used)], max_tool_calls=2)
    assert len(used) == 2
    assert len(models.requests) == 5


@pytest.mark.parametrize(
    "bad_reply, feedback",
    [
        (says("Here is my report"), "Plain text replies are not read"),
        (calls(("finish", {"facts": "not a list"})), "facts: Input should be a valid"),
        (calls(("finish", '{"facts": ["cut of')), "Invalid JSON"),
        (calls(("search", {"query": "AI"}), ("finish", {"facts": ["guess"]})), "Read the other results first"),
        (calls(("finish", {"facts": []})), "Give at least one fact."),
    ],
)
def test_a_bad_ending_is_explained_and_can_be_corrected(bad_reply, feedback):
    models = FakeModels(small=[bad_reply, DONE])
    result = run(
        models,
        tools=[search_tool()],
        check=lambda report: None if report.facts else "Give at least one fact.",
    )
    assert result.facts == ["a"]
    assert feedback in last_message(models)


def test_gives_up_after_three_bad_endings():
    models = FakeModels(small=[says("no")] * 9)
    with pytest.raises(AgentError, match="did not finish"):
        run(models)
    assert len(models.requests) == 3


def test_a_refused_request_becomes_an_agent_error():
    with pytest.raises(AgentError, match="worker stopped: HTTP 400"):
        run(FakeModels(small=[]))


def test_a_manager_uses_other_agents_as_tools_and_survives_their_failure():
    """The shape of the real system: the Manager's tools are agents."""

    class Decision(BaseModel):
        posts: int
        reason: str = ""

    models = FakeModels(
        big=[
            calls(("research", {"focus": "retail"})),
            calls(("write", {"idea": "a"})),
            calls(("finish", {"posts": 0})),
            calls(("finish", {"posts": 0, "reason": "The writer failed."})),
        ],
        small=[calls(("search", {"query": "retail AI"})), DONE],
        writer=[says("no")] * 3,
    )

    async def go():
        async with models.client() as llm:
            researcher = Agent("researcher", "small", "Research.", Report, tools=[search_tool()])
            copywriter = Agent("copywriter", "writer", "Write.", Report)

            @tool
            async def research(focus: str) -> Report:
                """Find trends."""
                return await researcher.run(llm, focus)

            @tool
            async def write(idea: str) -> Report:
                """Write a post."""
                return await copywriter.run(llm, idea)

            manager = Agent(
                "manager",
                "big",
                "Manage.",
                Decision,
                tools=[research, write],
                max_tool_calls=25,
                check=lambda decision: None if decision.posts or decision.reason else "Give a reason.",
            )
            return await manager.run(llm, "Make posts")

    assert asyncio.run(go()).reason == "The writer failed."
    answers = [item["content"] for item in models.requests[-1]["messages"] if item["role"] == "tool"]
    assert answers[0] == '{"facts":["a"]}'
    assert answers[1].startswith("ERROR: copywriter did not finish")
    assert answers[2] == "ERROR: Give a reason."
    assert len(set(models.sessions)) == 3  # Each agent has its own conversation.
