"""First-run wizard: three questions, every one of them has a no-account answer."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import questionary

from magnum import config as config_module
from magnum.config import Config
from magnum.llm import get_llm
from magnum.llm.base import LLM, LLMError
from magnum.llm.claude_cli import cli_available
from magnum.payments.checkout import TEST_KEY_PREFIXES
from magnum.sites import cloudflare
from magnum.ui import console as ui

AI_LABELS = {
    "claude-cli": "Claude Code login",
    "api": "Anthropic API key",
    "none": "no AI, bundled sample output",
}
HOSTING_LABELS = {
    "local": "this computer only",
    "tunnel": "public link, no account",
    "cloudflare": "Cloudflare Pages",
}


class Cancelled(Exception):
    """The user pressed Ctrl+C or Esc in a prompt."""


def _ask(question: questionary.Question):
    answer = question.ask()
    if answer is None:
        raise Cancelled
    return answer


def run(current: Config | None = None) -> Config:
    """Ask the questions and save. Returns the config that was in place if the user backs out."""
    current = current or config_module.load()
    ui.banner("MAGNUM SETUP")
    ui.say("Three questions. Each has an option that needs no account, and you can rerun this any time with: magnum setup")
    ui.say()
    try:
        config = _choose_ai(current)
        config = _choose_hosting(config)
        config = _choose_payments(config)
    except Cancelled:
        ui.warn("Setup cancelled, nothing changed.")
        return current
    config.configured = True
    config_module.save(config)
    ui.ok("Saved. You're set.")
    return config


def _choose_ai(config: Config) -> Config:
    has_cli = cli_available()
    cli_note = "found on this machine, no key needed" if has_cli else "not installed"
    while True:
        mode = _ask(
            questionary.select(
                "How should Magnum talk to Claude?",
                choices=[
                    questionary.Choice(f"Claude Code login ({cli_note})", "claude-cli"),
                    questionary.Choice("Anthropic API key", "api"),
                    questionary.Choice("Skip: no AI, run on the bundled sample output", "none"),
                ],
                default="claude-cli" if has_cli else "none",
            )
        )
        candidate = replace(config, ai=mode)
        if mode == "none":
            return candidate
        if mode == "claude-cli" and not has_cli:
            ui.warn("Claude Code isn't installed. Install it with: npm install -g @anthropic-ai/claude-code")
            ui.say("Then run `claude` once to log in, and rerun `magnum setup`.")
            continue
        if mode == "api" and not candidate.api_key:
            candidate.anthropic_api_key = _ask(questionary.password("Anthropic API key (sk-ant-...):")).strip()

        error = _check_ai(get_llm(candidate))
        if error is None:
            ui.ok(f"Claude is reachable through your {AI_LABELS[mode]}.")
            return candidate
        ui.fail(error)


def _check_ai(llm: LLM) -> str | None:
    with ui.Heartbeat("CHECK", "Sending a test prompt to Claude"):
        try:
            asyncio.run(llm.check())
        except LLMError as error:
            return str(error)
    return None


def _choose_hosting(config: Config) -> Config:
    mode = _ask(
        questionary.select(
            "Where should the generated sites be hosted?",
            choices=[
                questionary.Choice("This computer only (localhost)", "local"),
                questionary.Choice("Public link, no account (temporary Cloudflare tunnel)", "tunnel"),
                questionary.Choice("Cloudflare Pages (log in with your browser, permanent URL)", "cloudflare"),
            ],
            default=config.hosting,
        )
    )
    if mode != "cloudflare":
        return replace(config, hosting=mode)
    project = _connect_cloudflare(config.cloudflare_project or "magnum-demo-sites")
    if project is None:
        ui.warn("Falling back to the no-account public link.")
        return replace(config, hosting="tunnel")
    return replace(config, hosting="cloudflare", cloudflare_project=project)


def _connect_cloudflare(default_project: str) -> str | None:
    """Log in through the browser and pick a Pages project name. None means it didn't work out."""
    if not cloudflare.available():
        ui.warn("Cloudflare Pages needs Node.js (for npx). Get it from https://nodejs.org")
        return None
    try:
        return _log_in_and_pick_project(default_project)
    except cloudflare.CloudflareError as error:
        ui.fail(str(error))
        return None


def _log_in_and_pick_project(default_project: str) -> str | None:
    with ui.Heartbeat("CLOUDFLARE", "Checking for an existing login"):
        account = cloudflare.whoami()
    if account is None:
        ui.say("Opening your browser to log in to Cloudflare (a free account works)...")
        if not cloudflare.login():
            ui.fail("Cloudflare login didn't complete.")
            return None
        account = cloudflare.whoami()
    ui.ok(f"Logged in to Cloudflare{f' as {account}' if account else ''}.")

    while True:
        project = _ask(questionary.text("Pages project name:", default=default_project)).strip().lower()
        if not project:
            continue
        if not cloudflare.project_exists(project):
            return project
        # deploying to a project that already exists replaces whatever it serves today
        replace_it = _ask(
            questionary.confirm(
                f'A Pages project named "{project}" already exists. Deploying replaces what it serves. Use it anyway?',
                default=False,
            )
        )
        if replace_it:
            return project


def _choose_payments(config: Config) -> Config:
    mode = _ask(
        questionary.select(
            "How should checkout work?",
            choices=[
                questionary.Choice("Simulated checkout page (no account)", "simulated"),
                questionary.Choice("Stripe test mode (paste a test secret key)", "stripe"),
            ],
            default="stripe" if config.stripe_key else "simulated",
        )
    )
    if mode == "simulated":
        return replace(config, stripe_api_key="")
    while True:
        key = _ask(questionary.password("Stripe test secret key (sk_test_...), blank to go back:")).strip()
        if not key:
            return replace(config, stripe_api_key="")
        if key.startswith(TEST_KEY_PREFIXES):
            return replace(config, stripe_api_key=key)
        ui.warn("That isn't a test key. This demo only takes keys starting with sk_test_ or rk_test_.")


def summary(config: Config) -> str:
    payments = "Stripe test mode" if config.stripe_key else "simulated checkout"
    return (
        f"{config.business_type}  |  Claude: {AI_LABELS[config.ai]}  |  "
        f"Hosting: {HOSTING_LABELS[config.hosting]}  |  Payments: {payments}"
    )
