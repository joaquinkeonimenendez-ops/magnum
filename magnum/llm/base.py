"""The one interface every phase uses to talk to Claude.

Two backends implement it: the Anthropic API (needs a key) and the Claude Code
CLI (reuses whatever login `claude` already has). Phases never care which.
"""

from __future__ import annotations

from typing import Callable, Literal, Protocol

Tier = Literal["fast", "smart"]  # fast for bulk scoring, smart for research and design


class LLMError(Exception):
    """The model call failed in a way worth showing the user (auth, quota, timeout)."""


class LLM(Protocol):
    name: str  # shown in the UI, e.g. "Anthropic API"

    def model_label(self, tier: Tier) -> str:
        """Human name of the model used for a tier, e.g. "Haiku 4.5"."""
        ...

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
        """Run one prompt and return the model's final text.

        web_search lets the model search and read the web before answering.
        on_progress gets short status strings ("searching: plumber website
        examples", "writing") for the heartbeat line. Raises LLMError on failure.
        """
        ...

    async def check(self) -> None:
        """Cheap call to confirm credentials work. Raises LLMError if they don't."""
        ...
