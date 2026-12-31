import asyncio
import json

import httpx
import pytest

from core import llm as llm_module
from core.llm import LLM, LLMError


def run_chat(handler, **kwargs):
    async def go():
        async with LLM("https://api.test/v1", "key", "agent/1", transport=httpx.MockTransport(handler)) as llm:
            return await llm.chat("model-a", [{"role": "user", "content": "hi"}], "ses_1", **kwargs)

    return asyncio.run(go())


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    recorded = []

    async def fake_sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(llm_module.asyncio, "sleep", fake_sleep)
    return recorded


def ok(content="hello"):
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}]})


def test_sends_the_headers_go_requires():
    seen = []

    def handler(request):
        seen.append(request)
        return ok()

    assert run_chat(handler, tools=[{"type": "function"}])["content"] == "hello"
    request = seen[0]
    assert str(request.url) == "https://api.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer key"
    assert request.headers["user-agent"] == "agent/1"
    assert request.headers["x-opencode-session"] == "ses_1"
    assert json.loads(request.content)["tools"] == [{"type": "function"}]


def test_retries_and_respects_retry_after(waits):
    replies = [httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(500), ok("done")]
    assert run_chat(lambda _: replies.pop(0))["content"] == "done"
    assert waits == [7, 4]


def test_retries_connection_errors_then_gives_up(waits):
    def handler(request):
        raise httpx.ConnectError("offline")

    with pytest.raises(LLMError, match="3 attempts.*offline"):
        run_chat(handler)
    assert len(waits) == 2


def test_refusal_is_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(403, json={"error": {"message": "OpenCode Go subscription required."}})

    with pytest.raises(LLMError, match="403.*subscription required"):
        run_chat(handler)
    assert len(calls) == 1


def test_unexpected_body_is_reported():
    with pytest.raises(LLMError, match="Unexpected response"):
        run_chat(lambda _: httpx.Response(200, text="<html>"))


def test_usage_is_added_up_per_model_even_when_parts_are_missing():
    message = {"choices": [{"message": {"role": "assistant", "content": "hi"}}]}
    full = {"prompt_tokens": 1200, "completion_tokens": 300, "opencode": {"allowance": 0.5}}
    replies = iter([message | {"usage": full}, message | {"usage": full}, message, message | {"usage": None}])

    async def go():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=next(replies)))
        async with LLM("https://api.test/v1", "key", "agent/1", transport=transport) as llm:
            for model in ("a", "a", "a", "b"):
                await llm.chat(model, [], "ses_1")
            return llm.usage

    usage = asyncio.run(go())
    assert usage["a"] == {"tokens": 3000, "plan_usage": 1.0}
    assert usage["b"]["tokens"] == 0
