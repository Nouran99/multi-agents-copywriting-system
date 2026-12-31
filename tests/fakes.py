"""A fake model API. The real client talks to it, so tests also cover what is sent."""

import json

import httpx

from core.llm import LLM


def says(text: str) -> dict:
    return {"role": "assistant", "content": text}


def calls(*requests: tuple[str, dict | str]) -> dict:
    """An assistant message that calls tools. Arguments can be a raw string, to test bad JSON."""
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": f"call_{number}",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments),
                },
            }
            for number, (name, arguments) in enumerate(requests)
        ],
    }


class FakeModels:
    """Gives each model its replies in order, and records every request."""

    def __init__(self, **replies: list[dict]):
        self.replies = replies
        self.requests: list[dict] = []
        self.sessions: list[str] = []

    def client(self) -> LLM:
        return LLM("https://api.test/v1", "key", "agent/1", transport=httpx.MockTransport(self._reply))

    def _reply(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        problem = _unanswered_call(body["messages"])
        if problem:
            return httpx.Response(400, text=problem)
        self.requests.append(body)
        self.sessions.append(request.headers["x-opencode-session"])
        queue = self.replies[body["model"]]
        if not queue:
            return httpx.Response(400, text=f"No reply left for {body['model']}")
        return httpx.Response(200, json={"choices": [{"message": queue.pop(0)}]})


def _unanswered_call(messages: list[dict]) -> str | None:
    """Real APIs refuse a conversation where a tool call has no answer right after it."""
    for index, message in enumerate(messages):
        expected = [call["id"] for call in message.get("tool_calls") or []]
        answers = [item.get("tool_call_id") for item in messages[index + 1 : index + 1 + len(expected)]]
        if answers != expected:
            return f"Unanswered tool calls: {expected}"
    return None
