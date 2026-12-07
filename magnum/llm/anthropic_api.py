"""Claude through the Anthropic API, for people who have an API key."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Callable, Iterator

import anthropic

from magnum.llm import model_id, model_label, tool_status
from magnum.llm.base import LLMError, Tier

# server-side tools: Anthropic runs the searches and page fetches, results come back in the same response
WEB_TOOLS = [
    {"type": "web_search_20260318", "name": "web_search", "max_uses": 8},
    {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 8},
]
MAX_RESUMES = 5


class AnthropicAPI:
    name = "Anthropic API"

    def __init__(self, api_key: str, *, http_client: Any = None):
        self._client = anthropic.AsyncAnthropic(api_key=api_key, http_client=http_client)

    def model_label(self, tier: Tier) -> str:
        return model_label(model_id(tier))

    async def complete(
        self,
        prompt: str,
        *,
        system: str = "",
        tier: Tier = "fast",
        web_search: bool = False,
        max_tokens: int = 4096,
        on_progress: Callable[[str], None] | None = None,
    ) -> str:
        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        request: dict[str, Any] = {"model": model_id(tier), "max_tokens": max_tokens, "messages": messages}
        if system:
            request["system"] = system
        if web_search:
            request["tools"] = WEB_TOOLS

        with _friendly_errors():
            message = await self._stream(request, on_progress)
            # a long search turn can pause; sending it back unchanged makes the server carry on
            for _ in range(MAX_RESUMES):
                if message.stop_reason != "pause_turn":
                    break
                messages.append({"role": "assistant", "content": message.content})
                if message.container:
                    request["container"] = message.container.id
                message = await self._stream(request, on_progress)

        if message.stop_reason == "refusal":
            raise LLMError("Claude declined this request.")
        if message.stop_reason == "pause_turn":
            raise LLMError("Claude was still searching after several resumes. Try again.")
        if message.stop_reason == "max_tokens":
            raise LLMError(f"The answer was cut off at {max_tokens} tokens.")
        return _final_text(message)

    async def check(self) -> None:
        with _friendly_errors():
            await self._client.messages.create(
                model=model_id("fast"),
                max_tokens=16,
                messages=[{"role": "user", "content": "Reply with: ok"}],
            )

    async def _stream(self, request: dict[str, Any], on_progress: Callable[[str], None] | None) -> anthropic.types.Message:
        async with self._client.messages.stream(**request) as stream:
            async for event in stream:
                status = _status(event)
                if status and on_progress:
                    on_progress(status)
            return await stream.get_final_message()


def _status(event: Any) -> str:
    if event.type == "content_block_start" and event.content_block.type == "text":
        return "writing"
    # tool input streams in pieces, it is only complete when the block stops
    if event.type == "content_block_stop" and event.content_block.type == "server_tool_use":
        return tool_status(event.content_block.name, event.content_block.input)
    return ""


def _final_text(message: anthropic.types.Message) -> str:
    """The answer itself: the text after the last tool call, not the "let me search" notes before it."""
    parts: list[str] = []
    for block in message.content:
        if block.type == "text":
            parts.append(block.text)
        elif block.type != "thinking":
            parts = []
    return "".join(parts).strip()


@contextmanager
def _friendly_errors() -> Iterator[None]:
    """Turns SDK exceptions into an LLMError a user can act on."""
    try:
        yield
    except anthropic.APIError as error:
        raise LLMError(_explain(error)) from error


def _explain(error: anthropic.APIError) -> str:
    if isinstance(error, anthropic.AuthenticationError):
        return "The Anthropic API key was rejected. Check the key in setup."
    if isinstance(error, anthropic.PermissionDeniedError):
        return f"This API key is not allowed to do that: {error.message}"
    if isinstance(error, anthropic.NotFoundError):
        return f"Model not found: {error.message}"
    if isinstance(error, anthropic.RateLimitError):
        return "Anthropic rate limit or spend cap reached. Wait a minute and try again."
    if isinstance(error, anthropic.APIStatusError):
        return f"Anthropic API error {error.status_code}: {error.message}"
    if isinstance(error, anthropic.APITimeoutError):
        return "The Anthropic API timed out."
    if isinstance(error, anthropic.APIConnectionError):
        return "Could not reach the Anthropic API. Check your internet connection."
    return f"Anthropic API error: {error.message}"
