import asyncio
import json
import sys

import anthropic
import pytest

from magnum.config import Config
from magnum.llm import LLMError, get_llm, model_id, model_label, strip_code_fence, tool_status
from magnum.llm import claude_cli
from magnum.llm.anthropic_api import AnthropicAPI
from magnum.llm.claude_cli import ClaudeCLI

httpx2 = pytest.importorskip("httpx2")  # the transport anthropic 1.x and later is built on


def test_model_env_override(monkeypatch):
    monkeypatch.setenv("MAGNUM_MODEL_FAST", "claude-haiku-4-5-20251001")
    assert model_id("fast") == "claude-haiku-4-5-20251001"
    assert ClaudeCLI().model_label("fast") == "Haiku 4.5"


def test_model_label():
    assert model_label("claude-haiku-5-5") == "Haiku 5.5"
    assert model_label("claude-sonnet-5") == "Sonnet 5"


def test_get_llm_follows_config():
    assert get_llm(Config(ai="none")) is None
    assert isinstance(get_llm(Config(ai="claude-cli")), ClaudeCLI)
    assert isinstance(get_llm(Config(ai="api", anthropic_api_key="sk-test")), AnthropicAPI)


def test_tool_status_reads_the_same_for_both_backends():
    assert tool_status("web_search", {"query": "plumber sites"}) == "searching: plumber sites"
    assert tool_status("WebSearch", {"query": "plumber sites"}) == "searching: plumber sites"
    assert tool_status("WebFetch", {"url": "https://example.com/a/b"}) == "reading: example.com"
    assert tool_status("code_execution", None) == "working"


def test_strip_code_fence():
    assert strip_code_fence("```html\n<p>hi</p>\n```") == "<p>hi</p>"
    assert strip_code_fence("  plain text ") == "plain text"
    assert strip_code_fence("see ```x``` inline") == "see ```x``` inline"


# Anthropic API backend, against a fake HTTP transport


def sse(blocks: list[dict], stop_reason: str = "end_turn") -> bytes:
    """A streamed Messages API response made of whole content blocks."""
    usage = {"input_tokens": 1, "output_tokens": 1}
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
               "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}
    events: list[dict] = [{"type": "message_start", "message": message}]
    for index, block in enumerate(blocks):
        start = dict(block)
        if block["type"] == "text":
            start["text"] = ""
            delta = {"type": "text_delta", "text": block["text"]}
        elif block["type"] == "server_tool_use":
            start["input"] = {}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        else:
            delta = None
        events.append({"type": "content_block_start", "index": index, "content_block": start})
        if delta:
            events.append({"type": "content_block_delta", "index": index, "delta": delta})
        events.append({"type": "content_block_stop", "index": index})
    events.append({"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                   "usage": {"output_tokens": 1}})
    events.append({"type": "message_stop"})
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def api_with(*responses) -> tuple[AnthropicAPI, list[dict]]:
    """An AnthropicAPI whose requests are answered in order by the given responses."""
    requests: list[dict] = []
    queue = list(responses)

    def handler(request):
        requests.append(json.loads(request.content))
        response = queue.pop(0)
        if isinstance(response, bytes):
            return httpx2.Response(200, content=response, headers={"content-type": "text/event-stream"})
        return response

    client = anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))
    return AnthropicAPI("sk-test", http_client=client), requests


def api_error(status: int, kind: str) -> "httpx2.Response":
    body = {"type": "error", "error": {"type": kind, "message": "nope"}}
    return httpx2.Response(status, json=body)


async def test_api_returns_text_and_sends_the_right_request():
    api, requests = api_with(sse([{"type": "text", "text": "hello"}]))
    seen: list[str] = []

    answer = await api.complete("hi", system="be brief", max_tokens=100, on_progress=seen.append)

    assert answer == "hello"
    assert seen == ["writing"]
    sent = requests[0]
    assert sent["model"] == "claude-haiku-5-5"
    assert sent["system"] == "be brief"
    assert sent["max_tokens"] == 100
    assert sent["stream"] is True
    assert "tools" not in sent


async def test_api_web_search_reports_progress_and_keeps_only_the_final_text():
    search = {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search", "input": {"query": "plumber sites"}}
    results = {"type": "web_search_tool_result", "tool_use_id": "srvtoolu_1", "content": []}
    api, requests = api_with(
        sse([{"type": "text", "text": "Let me look."}, search, results, {"type": "text", "text": "# Brief"}])
    )
    seen: list[str] = []

    answer = await api.complete("research", tier="smart", web_search=True, on_progress=seen.append)

    assert answer == "# Brief"
    assert seen == ["writing", "searching: plumber sites", "writing"]
    assert requests[0]["model"] == "claude-sonnet-5-5"
    assert [tool["name"] for tool in requests[0]["tools"]] == ["web_search", "web_fetch"]


async def test_api_resumes_a_paused_turn():
    search = {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search", "input": {"query": "q"}}
    api, requests = api_with(sse([search], stop_reason="pause_turn"), sse([{"type": "text", "text": "done"}]))

    assert await api.complete("research", web_search=True) == "done"
    assert len(requests) == 2
    resumed = requests[1]["messages"]
    assert [message["role"] for message in resumed] == ["user", "assistant"]
    assert resumed[1]["content"][0]["type"] == "server_tool_use"


@pytest.mark.parametrize(
    ("stop_reason", "expected"),
    [("max_tokens", "cut off"), ("refusal", "declined")],
)
async def test_api_unusable_answers_raise(stop_reason, expected):
    api, _ = api_with(sse([{"type": "text", "text": "partial"}], stop_reason=stop_reason))
    with pytest.raises(LLMError, match=expected):
        await api.complete("hi")


@pytest.mark.parametrize(
    ("status", "kind", "expected"),
    [
        (401, "authentication_error", "key was rejected"),
        (404, "not_found_error", "Model not found"),
        (400, "invalid_request_error", "API error 400"),
    ],
)
async def test_api_errors_become_llm_errors(status, kind, expected):
    api, _ = api_with(api_error(status, kind))
    with pytest.raises(LLMError, match=expected):
        await api.complete("hi")


async def test_api_check_fails_on_a_bad_key():
    api, _ = api_with(api_error(401, "authentication_error"))
    with pytest.raises(LLMError, match="key was rejected"):
        await api.check()


# Claude CLI backend, against a small script that stands in for `claude`

FAKE_CLAUDE = r"""
import json, sys, time
mode = sys.argv[1]
if mode == "deaf":
    sys.exit("refusing to start")
prompt = sys.stdin.read()

def emit(event):
    print(json.dumps(event), flush=True)

emit({"type": "system", "subtype": "init"})
if mode == "answer":
    emit({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "WebSearch", "input": {"query": "plumber sites"}}]}})
    emit({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "WebFetch", "input": {"url": "https://example.com/x"}}]}})
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "ignored"}]}})
    emit({"type": "result", "is_error": False, "stop_reason": "end_turn", "result": "echo: " + prompt})
elif mode == "huge":
    emit({"type": "result", "is_error": False, "result": "x" * 300000})
elif mode == "logged-out":
    emit({"type": "result", "is_error": True, "result": "Not logged in · Please run /login"})
elif mode == "limit":
    emit({"type": "result", "is_error": True, "api_error_status": 429, "result": "5-hour limit reached"})
elif mode == "crash":
    print("something broke", flush=True)
    sys.exit(3)
elif mode == "hang":
    time.sleep(60)
"""


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """Makes ClaudeCLI run the stand-in script in the given mode instead of the real CLI."""
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    started: list[dict] = []

    def use(mode: str) -> list[dict]:
        def command(executable, model, system_file, web_search):
            started.append({"model": model, "system": system_file.read_text(encoding="utf-8"), "cwd_files": [
                path.name for path in system_file.parent.iterdir()]})
            return [sys.executable, str(script), mode]

        monkeypatch.setattr(claude_cli, "_command", command)
        monkeypatch.setattr(claude_cli, "_executable", lambda: "claude")
        return started

    return use


async def test_cli_sends_prompt_on_stdin_and_reports_progress(fake_claude):
    started = fake_claude("answer")
    seen: list[str] = []

    answer = await ClaudeCLI().complete('say "hi"\nplease', system="be brief", tier="smart", on_progress=seen.append)

    assert answer == 'echo: say "hi"\nplease'
    assert seen == ["searching: plumber sites", "reading: example.com", "writing"]
    assert started[0]["model"] == "claude-sonnet-5-5"
    assert started[0]["system"] == "be brief"
    assert started[0]["cwd_files"] == ["system.txt"]


async def test_cli_reads_a_result_far_longer_than_one_pipe_buffer(fake_claude):
    fake_claude("huge")
    assert len(await ClaudeCLI().complete("big")) == 300000


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("logged-out", "not logged in"),
        ("limit", "usage limit reached: 5-hour limit"),
        ("crash", "exited with code 3: something broke"),
    ],
)
async def test_cli_failures_become_llm_errors(fake_claude, mode, expected):
    fake_claude(mode)
    with pytest.raises(LLMError, match=expected):
        await ClaudeCLI().check()


async def test_cli_that_quits_before_reading_the_prompt_reports_what_it_printed(fake_claude):
    fake_claude("deaf")
    with pytest.raises(LLMError, match="exited with code 1: refusing to start"):
        await ClaudeCLI().complete("x" * 4_000_000)


async def test_cli_times_out_and_kills_the_process(fake_claude, monkeypatch):
    fake_claude("hang")
    monkeypatch.setitem(claude_cli.TIMEOUT_SECONDS, "fast", 1)
    stopped: list[int | None] = []
    real_stop = claude_cli._stop

    async def stop(process):
        await real_stop(process)
        stopped.append(process.returncode)

    monkeypatch.setattr(claude_cli, "_stop", stop)
    with pytest.raises(LLMError, match="did not answer"):
        await ClaudeCLI().complete("hi")
    assert stopped and stopped[0] is not None


async def test_cli_kills_the_process_when_the_caller_is_cancelled(fake_claude, monkeypatch):
    fake_claude("hang")
    stopped: list[int | None] = []
    real_stop = claude_cli._stop

    async def stop(process):
        await real_stop(process)
        stopped.append(process.returncode)

    monkeypatch.setattr(claude_cli, "_stop", stop)
    task = asyncio.create_task(ClaudeCLI().complete("hi"))
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stopped and stopped[0] is not None


async def test_cli_missing_executable(monkeypatch):
    monkeypatch.setattr(claude_cli, "_executable", lambda: None)
    assert claude_cli.cli_available() is False
    with pytest.raises(LLMError, match="not found"):
        await ClaudeCLI().complete("hi")


def test_cli_command_only_allows_web_tools_when_asked(tmp_path):
    system_file = tmp_path / "system.txt"
    plain = claude_cli._command("claude", "claude-haiku-5-5", system_file, web_search=False)
    web = claude_cli._command("claude", "claude-haiku-5-5", system_file, web_search=True)

    assert plain[plain.index("--tools") + 1] == ""
    assert "--allowed-tools" not in plain
    assert web[web.index("--tools") + 1] == "WebSearch,WebFetch"
    assert web[web.index("--allowed-tools") + 1] == "WebSearch,WebFetch"
    assert "--print" in plain and "--dangerously-skip-permissions" not in web
