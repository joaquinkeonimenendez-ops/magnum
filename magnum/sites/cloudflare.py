"""Cloudflare Pages hosting through `npx wrangler`, so nothing has to be installed globally."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

BRANCH = "main"
ANSI = re.compile(r"\x1b\[[0-9;]*m")
EMAIL = re.compile(r"associated with the email ([^\s!]+@[^\s!]+?)[.!]?\s")
DEPLOYMENT_URL = re.compile(r"https://(?:[a-z0-9]+\.)?([a-z0-9-]+\.pages\.dev)")


class CloudflareError(Exception):
    """A wrangler command failed, timed out, or Node.js is missing."""


def available() -> bool:
    return bool(shutil.which("node") and shutil.which("npx"))


def _command(*args: str) -> list[str]:
    # on Windows npx is npx.cmd, which only runs when called by its full path
    npx = shutil.which("npx")
    if not npx:
        raise CloudflareError("Node.js is not installed, Cloudflare Pages hosting needs npx.")
    return [npx, "--yes", "wrangler", *args]


def _run(*args: str, cwd: Path | None = None, timeout: float = 600) -> str:
    """Run a wrangler command and return what it printed, colors removed."""
    try:
        result = subprocess.run(
            _command(*args),
            cwd=cwd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "NO_COLOR": "1"},
        )
    except subprocess.TimeoutExpired as error:
        raise CloudflareError(f"wrangler {' '.join(args[:2])} took longer than {timeout:.0f}s") from error
    output = ANSI.sub("", result.stdout + result.stderr)
    if result.returncode != 0:
        raise CloudflareError(f"wrangler {' '.join(args[:2])} failed: {_reason(output)}")
    return output


def _reason(output: str) -> str:
    """The one line of a failed wrangler run that says what went wrong."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    for line in lines:
        if "[ERROR]" in line:
            return line.split("[ERROR]", 1)[1].strip() or line
    return lines[-1] if lines else "no output"


def _account(output: str) -> str | None:
    email = EMAIL.search(output + " ")
    if email:
        return email.group(1)
    return "API token" if "You are logged in" in output else None


def whoami() -> str | None:
    """The logged-in Cloudflare account, or None when wrangler has no login."""
    try:
        return _account(_run("whoami", timeout=120))
    except CloudflareError:
        return None


def login() -> bool:
    """Run wrangler's browser login in the foreground so the user sees its prompts."""
    return subprocess.run(_command("login")).returncode == 0


def _listed(output: str, project: str) -> bool:
    """Whether a `pages project list` table has a row for this project name."""
    for line in output.splitlines():
        cells = [cell.strip() for cell in re.split(r"[│|]", line)]
        if len(cells) > 2 and cells[1] == project:
            return True
    return False


def project_exists(project: str) -> bool:
    return _listed(_run("pages", "project", "list", timeout=120), project)


def _site_url(output: str) -> str:
    """Wrangler prints the per-deployment URL (https://<hash>.<site>.pages.dev); return the stable one."""
    found = DEPLOYMENT_URL.findall(output)
    if not found:
        raise CloudflareError(f"The deploy finished but printed no pages.dev URL:\n{output.strip()}")
    return f"https://{found[-1]}"


def deploy(project: str, folder: Path) -> str:
    """Upload the folder to a Pages project, creating the project first if it is new."""
    if not project_exists(project):
        _run("pages", "project", "create", project, "--production-branch", BRANCH)
    # deploying to a project that already exists replaces everything it serves
    output = _run(
        "pages", "deploy", str(folder), "--project-name", project, "--branch", BRANCH, "--commit-dirty=true",
        cwd=folder.parent,
    )
    return _site_url(output)
