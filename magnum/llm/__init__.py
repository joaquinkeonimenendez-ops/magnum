"""Picks the Claude backend from the config, plus the few things both backends share."""

from __future__ import annotations

import os
import re
from urllib.parse import urlparse

from magnum.config import Config
from magnum.llm.base import LLM, LLMError, Tier

__all__ = [
    "LLM",
    "LLMError",
    "Tier",
    "extract_html",
    "get_llm",
    "model_id",
    "model_label",
    "strip_code_fence",
    "tool_status",
]

DEFAULT_MODELS: dict[Tier, str] = {"fast": "claude-haiku-5-5", "smart": "claude-sonnet-5-5"}
MODEL_ENV: dict[Tier, str] = {"fast": "MAGNUM_MODEL_FAST", "smart": "MAGNUM_MODEL_SMART"}


def get_llm(config: Config) -> LLM | None:
    if config.ai == "api":
        from magnum.llm.anthropic_api import AnthropicAPI

        return AnthropicAPI(config.api_key)
    if config.ai == "claude-cli":
        from magnum.llm.claude_cli import ClaudeCLI

        return ClaudeCLI()
    return None


def model_id(tier: Tier) -> str:
    return os.environ.get(MODEL_ENV[tier]) or DEFAULT_MODELS[tier]


def model_label(model: str) -> str:
    """claude-haiku-5-5 -> "Haiku 5.5"."""
    family, *version = model.removeprefix("claude-").split("-")
    numbers = [part for part in version if part.isdigit() and len(part) < 3]
    return f"{family.capitalize()} {'.'.join(numbers)}".strip()


def tool_status(tool: str, tool_input: object) -> str:
    """One short progress line for a web tool call, the same wording from both backends."""
    args = tool_input if isinstance(tool_input, dict) else {}
    kind = tool.lower().replace("_", "")
    if kind == "websearch" and args.get("query"):
        return f"searching: {str(args['query'])[:60]}"
    if kind == "webfetch" and args.get("url"):
        return f"reading: {urlparse(str(args['url'])).netloc or str(args['url'])[:60]}"
    return "working"


def strip_code_fence(text: str) -> str:
    """Models sometimes wrap a whole document in ``` fences even when told not to."""
    fenced = re.fullmatch(r"\s*```[\w-]*\n(.*?)\n?```\s*", text, re.DOTALL)
    return (fenced.group(1) if fenced else text).strip()


def extract_html(answer: str) -> str:
    """The HTML document inside the model's answer, without fences or chatter around it."""
    text = strip_code_fence(answer)
    start = re.search(r"<!--\s*name:|<!DOCTYPE|<html", text, re.IGNORECASE)
    end = text.lower().rfind("</html>")
    if not start or end < start.start():
        raise LLMError("Claude did not return a complete HTML document.")
    return text[start.start() : end + len("</html>")] + "\n"
