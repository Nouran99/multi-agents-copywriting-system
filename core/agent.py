"""The loop every agent runs: ask the model, run the tools it chose, repeat until it finishes.

An agent ends by calling `finish` with a result that fits its Pydantic model, so the next step
always gets checked data and never free text. Python counts every call, so no agent runs forever.
"""

import logging
from collections.abc import Callable, Iterable
from typing import Generic, TypeVar

from pydantic import BaseModel

from core.llm import LLM, LLMError
from core.tools import Tool, Toolbox, ToolError, parse, schema

log = logging.getLogger("agents")

FINISH = "finish"
MAX_MISTAKES = 3  # Wrong or missing `finish` calls, and tool calls made after the limit.

RULES = """
## How to work
- When you are done, call `finish` on its own with your result. Plain text replies are not read."""

TOOL_RULES = """
- You can make up to {limit} tool calls. Failed calls count.
- If a tool returns an ERROR, change your approach or finish with what you have."""

Result = TypeVar("Result", bound=BaseModel)


class AgentError(ToolError):
    """An agent could not finish. It is a ToolError, so a manager agent can read it and continue."""


class Agent(Generic[Result]):
    def __init__(
        self,
        name: str,
        model: str,
        instructions: str,
        result: type[Result],
        tools: Iterable[Tool] = (),
        max_tool_calls: int = 8,
        check: Callable[[Result], str | None] | None = None,
    ):
        """`check` may return a problem with a result. The agent must then correct it."""
        self.name = name
        self.model = model
        self.result = result
        self.max_tool_calls = max_tool_calls
        self.check = check
        self.toolbox = Toolbox(tools)
        self.instructions = instructions.rstrip() + "\n" + RULES
        if self.toolbox.schemas():
            self.instructions += TOOL_RULES.format(limit=max_tool_calls)
        if FINISH in self.toolbox:
            raise ValueError(f"{FINISH} is reserved for the agent's result.")

    async def run(self, llm: LLM, task: str) -> Result:
        """Work on one task in a new conversation."""
        session = llm.new_session()
        schemas = [*self.toolbox.schemas(), schema(FINISH, "Hand in your final result.", self.result)]
        messages = [{"role": "system", "content": self.instructions}, {"role": "user", "content": task}]
        calls_left = self.max_tool_calls
        mistakes = 0
        problem = ""

        while mistakes < MAX_MISTAKES:
            try:
                reply = await llm.chat(self.model, messages, session, tools=schemas)
            except LLMError as error:
                raise AgentError(f"{self.name} stopped: {error}") from error
            messages.append(reply)
            calls = reply.get("tool_calls") or []

            if not calls:
                mistakes += 1
                problem = f"Plain text replies are not read. Call `{FINISH}` with your result."
                messages.append({"role": "user", "content": problem})
                continue

            if all(call["function"]["name"] == FINISH for call in calls):
                try:
                    result = self._accept(calls[0]["function"]["arguments"])
                except ToolError as error:
                    mistakes += 1
                    problem = str(error)
                    messages += [_answer(call, f"ERROR: {problem}") for call in calls]
                    log.info("%s: result rejected: %s", self.name, _short(problem))
                    continue
                log.info("%s: finished", self.name)
                return result

            worked = False
            for call in calls:
                name, arguments = call["function"]["name"], call["function"]["arguments"]
                if name == FINISH:
                    answer = f"ERROR: Read the other results first, then call `{FINISH}` on its own."
                elif calls_left == 0:
                    problem = f"No tool calls left. Call `{FINISH}` with what you have."
                    answer = f"ERROR: {problem}"
                else:
                    calls_left -= 1
                    worked = True
                    log.info("%s: %s %s", self.name, name, _short(arguments))
                    answer = await self.toolbox.call(name, arguments)
                    log.info("%s: %s returned %s", self.name, name, _short(answer))
                messages.append(_answer(call, answer))
            if not worked:
                mistakes += 1

        raise AgentError(f"{self.name} did not finish. Last problem: {problem}")

    def _accept(self, arguments: str) -> Result:
        result = parse(self.result, arguments)
        problem = self.check(result) if self.check else None
        if problem:
            raise ToolError(problem)
        return result


def _answer(call: dict, content: str) -> dict:
    return {"role": "tool", "tool_call_id": call["id"], "content": content}


def _short(text: str, limit: int = 200) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit] + "..."
