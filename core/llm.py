"""A small client for any API that follows OpenAI's Chat Completions format."""

import asyncio
import uuid

import httpx

RETRY_STATUSES = {408, 429, 500, 502, 503, 504}


class LLMError(Exception):
    """The model API refused the request or kept failing."""


class LLM:
    """One conversation-aware connection. Use it as `async with LLM(...) as llm`."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        user_agent: str,
        timeout_seconds: float = 180,
        max_attempts: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.max_attempts = max_attempts
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": user_agent},
            timeout=timeout_seconds,
            transport=transport,
        )

    async def __aenter__(self) -> "LLM":
        return self

    async def __aexit__(self, *_) -> None:
        await self._http.aclose()

    @staticmethod
    def new_session() -> str:
        """Go requires one stable ID per conversation."""
        return f"ses_{uuid.uuid4().hex}"

    async def chat(
        self,
        model: str,
        messages: list[dict],
        session_id: str,
        tools: list[dict] | None = None,
    ) -> dict:
        """Send the conversation and return the assistant's message."""
        body = {"model": model, "messages": messages}
        if tools:
            body["tools"] = tools

        for attempt in range(1, self.max_attempts + 1):
            wait = 2**attempt
            try:
                response = await self._http.post(
                    "chat/completions", json=body, headers={"x-opencode-session": session_id}
                )
            except httpx.TransportError as error:
                problem = f"{type(error).__name__}: {error}"
            else:
                if response.is_success:
                    return self._message(response)
                problem = f"HTTP {response.status_code}: {response.text[:500]}"
                if response.status_code not in RETRY_STATUSES:
                    raise LLMError(problem)
                wait = _retry_after(response) or wait
            if attempt < self.max_attempts:
                await asyncio.sleep(min(wait, 60))
        raise LLMError(f"Failed after {self.max_attempts} attempts. {problem}")

    @staticmethod
    def _message(response: httpx.Response) -> dict:
        try:
            return response.json()["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LLMError(f"Unexpected response: {response.text[:500]}") from error


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return float(response.headers["retry-after"])
    except (KeyError, ValueError):
        return None
