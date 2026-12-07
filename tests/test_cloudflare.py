import subprocess

import pytest

from magnum.sites import cloudflare
from magnum.sites.cloudflare import CloudflareError

PROJECT_LIST = """
 ⛅️ wrangler 4.61.0
───────────────────
┌──────────────┬────────────────────────┬──────────────┬───────────────┐
│ Project Name │ Project Domains        │ Git Provider │ Last Modified │
├──────────────┼────────────────────────┼──────────────┼───────────────┤
│ magnum-demo  │ magnum-demo-7ab.pages.dev │ No        │ 2 days ago    │
├──────────────┼────────────────────────┼──────────────┼───────────────┤
│ portfolio    │ portfolio.pages.dev    │ Yes          │ 1 month ago   │
└──────────────┴────────────────────────┴──────────────┴───────────────┘
"""
DEPLOY_OUTPUT = """
✨ Success! Uploaded 12 files (3.21 sec)
🌎 Deploying...
✨ Deployment complete! Take a peek over at https://4f1c2d3e.magnum-demo-7ab.pages.dev
"""


@pytest.fixture
def wrangler(monkeypatch):
    """Record wrangler calls and answer them from a table of canned outputs."""
    calls: list[list[str]] = []
    answers = {"list": PROJECT_LIST, "deploy": DEPLOY_OUTPUT, "create": "✨ Successfully created the project."}

    def fake_run(command, **options):
        calls.append(command)
        step = "deploy" if command[4] == "deploy" else command[5]
        return subprocess.CompletedProcess(command, 0, stdout=answers[step], stderr="")

    monkeypatch.setattr(cloudflare.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cloudflare.subprocess, "run", fake_run)
    return calls


def test_commands_go_through_npx(monkeypatch):
    monkeypatch.setattr(cloudflare.shutil, "which", lambda name: "C:/nodejs/npx.cmd")
    assert cloudflare._command("whoami") == ["C:/nodejs/npx.cmd", "--yes", "wrangler", "whoami"]


def test_missing_node_is_reported(monkeypatch):
    monkeypatch.setattr(cloudflare.shutil, "which", lambda name: None)
    assert cloudflare.available() is False
    with pytest.raises(CloudflareError, match="Node.js"):
        cloudflare._command("whoami")


def test_account_from_whoami_output():
    logged_in = "👋 You are logged in with an OAuth Token, associated with the email sam@example.com.\n┌─────"
    assert cloudflare._account(logged_in) == "sam@example.com"
    assert cloudflare._account("You are logged in with an API Token.") == "API token"
    assert cloudflare._account("Not logged in.") is None


def test_project_is_found_by_exact_name():
    assert cloudflare._listed(PROJECT_LIST, "magnum-demo") is True
    assert cloudflare._listed(PROJECT_LIST, "magnum") is False
    assert cloudflare._listed(PROJECT_LIST, "portfolio.pages.dev") is False


def test_stable_url_from_deploy_output():
    assert cloudflare._site_url(DEPLOY_OUTPUT) == "https://magnum-demo-7ab.pages.dev"
    with pytest.raises(CloudflareError, match="no pages.dev URL"):
        cloudflare._site_url("Deploying...")


def test_deploy_to_existing_project_does_not_create_it(wrangler, tmp_path):
    url = cloudflare.deploy("magnum-demo", tmp_path / "sites")

    assert url == "https://magnum-demo-7ab.pages.dev"
    assert [call[3:6] for call in wrangler] == [["pages", "project", "list"], ["pages", "deploy", str(tmp_path / "sites")]]
    assert wrangler[-1][6:] == ["--project-name", "magnum-demo", "--branch", "main", "--commit-dirty=true"]


def test_deploy_creates_a_missing_project_first(wrangler, tmp_path):
    cloudflare.deploy("brand-new", tmp_path / "sites")

    assert wrangler[1][3:] == ["pages", "project", "create", "brand-new", "--production-branch", "main"]
    assert wrangler[2][3:5] == ["pages", "deploy"]


def test_failed_command_raises_with_wrangler_output(monkeypatch):
    def fake_run(command, **options):
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="\x1b[31mNot logged in.\x1b[0m")

    monkeypatch.setattr(cloudflare.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cloudflare.subprocess, "run", fake_run)

    with pytest.raises(CloudflareError, match="^wrangler pages project failed: Not logged in.$"):
        cloudflare.project_exists("magnum-demo")
    assert cloudflare.whoami() is None


def test_failure_reason_is_the_error_line_not_the_whole_log():
    output = """
 ⛅️ wrangler 4.61.0
✘ [ERROR] A request to the Cloudflare API failed.

🪵  Logs were written to "C:/Users/me/.wrangler/logs/wrangler.log"
"""
    assert cloudflare._reason(output) == "A request to the Cloudflare API failed."
    assert cloudflare._reason("") == "no output"
