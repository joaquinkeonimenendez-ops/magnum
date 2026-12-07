"""Claude through the Claude Code CLI, reusing whatever login `claude` already has.

Runs `claude -p` headless from an empty temp folder and reads its stream-json
output, one JSON event per line, so progress shows up as it happens.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from magnum.llm import model_id, model_label, tool_status
from magnum.llm.base import LLMError, Tier

WEB_TOOLS = "WebSearch,WebFetch"
DEFAULT_SYSTEM = "You are a careful assistant. Answer with exactly what was asked for."
TIMEOUT_SECONDS: dict[Tier, int] = {"fast": 180, "smart": 1500}
# a whole generated site arrives as one JSON line, far past asyncio's 64 KB default
LINE_LIMIT = 32 * 1024 * 1024


def cli_available() -> bool:
    return _executable() is not None


def _executable() -> str | None:
    # on Windows this finds claude.exe or the npm claude.cmd shim
    return shutil.which("claude")


class ClaudeCLI:
    name = "Claude Code login"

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
        # max_tokens has no CLI flag, the CLI uses the model's own output limit
        executable = _executable()
        if executable is None:
            raise LLMError("The `claude` command was not found. Install Claude Code or pick another AI option in setup.")

        with tempfile.TemporaryDirectory(prefix="magnum-claude-", ignore_cleanup_errors=True) as folder:
            # the system prompt travels as a file: long quoted text is not safe as a .cmd argument
            system_file = Path(folder) / "system.txt"
            system_file.write_text(system or DEFAULT_SYSTEM, encoding="utf-8")
            command = _command(executable, model_id(tier), system_file, web_search)
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=folder,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                limit=LINE_LIMIT,
            )
            try:
                async with asyncio.timeout(TIMEOUT_SECONDS[tier]):
                    return await _converse(process, prompt, on_progress)
            except TimeoutError as error:
                raise LLMError(f"Claude did not answer within {TIMEOUT_SECONDS[tier] // 60} minutes.") from error
            finally:
                # also runs when the caller is cancelled, so no claude process is left behind
                await _stop(process)

    async def check(self) -> None:
        await self.complete("Reply with: ok", tier="fast")


def _command(executable: str, model: str, system_file: Path, web_search: bool) -> list[str]:
    command = [
        executable,
        "--print",
        "--model", model,
        "--output-format", "stream-json",
        "--verbose",  # stream-json needs it in print mode
        "--system-prompt-file", str(system_file),
        "--safe-mode",  # no CLAUDE.md, hooks, skills or plugins from this machine
        "--strict-mcp-config",  # and none of its MCP servers
        "--disable-slash-commands",
        "--no-session-persistence",
        "--permission-mode", "dontAsk",
        "--tools", WEB_TOOLS if web_search else "",
    ]
    if web_search:
        command += ["--allowed-tools", WEB_TOOLS]
    return command


async def _converse(
    process: asyncio.subprocess.Process, prompt: str, on_progress: Callable[[str], None] | None
) -> str:
    assert process.stdin and process.stdout
    try:
        process.stdin.write(prompt.encode("utf-8"))
        await process.stdin.drain()
        process.stdin.close()
    except ConnectionError:
        pass  # it quit before reading the prompt, and what it printed says why

    stray: list[str] = []  # anything that is not an event, usually an error printed by the CLI
    async for raw in process.stdout:
        line = raw.decode("utf-8", errors="replace").strip()
        event = _parse(line)
        if event is None:
            stray.append(line)
            continue
        if event.get("type") == "assistant" and on_progress:
            for status in _statuses(event):
                on_progress(status)
        if event.get("type") == "result":
            return _result(event)

    code = await process.wait()
    detail = " ".join(part for part in stray[-3:] if part) or "no output"
    raise LLMError(f"Claude Code exited with code {code}: {detail[:300]}")


def _parse(line: str) -> dict[str, Any] | None:
    if not line.startswith("{"):
        return None
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return None
    return event if isinstance(event, dict) else None


def _statuses(event: dict[str, Any]) -> list[str]:
    statuses = []
    for block in event.get("message", {}).get("content", []):
        if block.get("type") == "tool_use":
            statuses.append(tool_status(block.get("name", ""), block.get("input")))
        elif block.get("type") == "text":
            statuses.append("writing")
    return statuses


def _result(event: dict[str, Any]) -> str:
    text = str(event.get("result") or "").strip()
    if event.get("is_error"):
        raise LLMError(_explain(text, event.get("api_error_status")))
    if event.get("stop_reason") == "refusal":
        raise LLMError("Claude declined this request.")
    if event.get("stop_reason") == "max_tokens":
        raise LLMError("The answer was cut off at the model's output limit.")
    return text


def _explain(text: str, status: object) -> str:
    lowered = text.lower()
    if status in (401, 403) or "/login" in lowered or "not logged in" in lowered:
        return "Claude Code is not logged in. Run `claude` once, sign in, then try again."
    if status == 429 or "limit" in lowered:
        return f"Claude usage limit reached: {text}"
    return f"Claude Code failed: {text or 'no details given'}"


async def _stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    if sys.platform == "win32":
        # the .cmd shim starts node as a grandchild, so take the whole tree down
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        process.kill()
    await process.wait()
