"""Command line entry point. `magnum` alone opens the menu, subcommands run one phase."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from magnum import __version__, paths
from magnum import config as config_module
from magnum.config import Config
from magnum.ui import console as ui

if TYPE_CHECKING:
    from magnum.session import Session


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="magnum",
        description="Find local businesses with no website, build them one with Claude, and sell it.",
    )
    parser.add_argument("--version", action="version", version=f"magnum {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")

    commands.add_parser("setup", help="choose how to connect Claude, hosting and payments")

    demo = commands.add_parser("demo", help="run phases 1-5 end to end, then open the sales console")
    demo.add_argument("--live", action="store_true", help="scrape Google Maps instead of using sample leads")
    demo.add_argument("--limit", type=int, default=12, help="how many leads to take through (default 12)")
    demo.add_argument("--no-sell", action="store_true", help="stop after deploying")

    scrape = commands.add_parser("scrape", help="phase 1: find businesses with no website on Google Maps")
    scrape.add_argument("--cities", help='cities separated by ";", e.g. "Sacramento, CA; Tucson, AZ"')
    scrape.add_argument("--limit", type=int, default=20, help="stop after this many leads (default 20)")
    scrape.add_argument("--workers", type=int, default=3, help="parallel browser tabs (default 3)")
    scrape.add_argument("--sample", action="store_true", help="load the bundled fictional leads instead")
    scrape.add_argument("--show-browser", action="store_true", help="watch the browser work")

    commands.add_parser("qualify", help="phase 2: Claude scores every new lead")
    commands.add_parser("research", help="phase 3: Claude researches the industry and writes a design brief")

    generate = commands.add_parser("generate", help="phase 4: Claude writes a new site template")
    generate.add_argument("--count", type=int, default=1, help="how many templates (default 1)")

    deploy = commands.add_parser("deploy", help="phase 5: build a site per qualified lead and host it")
    deploy.add_argument("--limit", type=int, default=10, help="how many sites to build (default 10)")
    deploy.add_argument("--show-browser", action="store_true", help="watch the browser collect photos and reviews")

    commands.add_parser("sell", help="phase 6: the sales console")
    commands.add_parser("doctor", help="check what is installed and connected")
    commands.add_parser("reset", help="delete all leads, sites and settings")
    return parser


def main(argv: list[str] | None = None) -> int:
    _use_utf8()
    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    except KeyboardInterrupt:
        ui.say()
        ui.warn("Stopped.")
        return 130


def _use_utf8() -> None:
    # windows pipes default to cp1252, which can't print the box characters
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def _run(args: argparse.Namespace) -> int:
    if args.command == "doctor":
        return doctor()
    if args.command == "reset":
        return reset()
    if args.command == "setup":
        from magnum.ui import setup

        setup.run()
        return 0

    from magnum.llm.base import LLMError
    from magnum.session import Session
    from magnum.sites.hosting import HostingError

    session = Session.open(_configured())
    try:
        _run_phase(session, args)
    except (LLMError, HostingError) as error:
        ui.fail(str(error))
        return 1
    finally:
        session.close()
    return 0


def _configured() -> Config:
    """Saved settings, running the wizard first if this is a fresh clone."""
    config = config_module.load()
    if config.configured:
        return config
    if not _interactive():
        # nobody to ask (CI, piped output): the zero-account defaults still run everything
        return config
    from magnum.ui import setup

    return setup.run(config)


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _run_phase(session: Session, args: argparse.Namespace) -> None:
    from magnum import pipeline

    command = args.command
    if command is None:
        from magnum.ui import menu

        menu.run(session)
    elif command == "demo":
        pipeline.run_all(session, live=args.live, limit=args.limit)
        _after_demo(session, sell=not args.no_sell and _interactive())
    elif command == "scrape":
        cities = [c.strip() for c in args.cities.split(";") if c.strip()] if args.cities else None
        pipeline.scrape(session, sample=args.sample, cities=cities, limit=args.limit,
                        workers=args.workers, headless=not args.show_browser)
    elif command == "qualify":
        pipeline.qualify(session)
    elif command == "research":
        pipeline.research(session)
    elif command == "generate":
        pipeline.generate(session, count=args.count)
    elif command == "deploy":
        pipeline.deploy(session, limit=args.limit, headless=not args.show_browser)
        _hold_open(session)
    elif command == "sell":
        pipeline.sell(session)


def _after_demo(session: Session, *, sell: bool) -> None:
    from magnum import pipeline

    ui.say()
    ui.rule()
    ui.say("Phase 6/6: Sell", style=f"bold {ui.LABEL}")
    ui.rule()
    if sell:
        pipeline.sell(session)
        return
    ui.say("Sites are in " + str(paths.SITES))
    ui.say("Open the sales console with: magnum sell")


def _hold_open(session: Session) -> None:
    """Sites served from this machine go away when the process does, so wait for the user."""
    if session.config.hosting == "cloudflare" or not _interactive():
        return
    ui.say()
    ui.say(f"Serving at {session.hosting.public_url or session.hosting.local_url}  (Ctrl+C to stop)")
    try:
        input()
    except EOFError:
        pass


def doctor() -> int:
    """Print what Magnum can see. Nothing here is required, it shows what each option would use."""
    from magnum.ui import setup

    config = config_module.load()
    ui.banner("MAGNUM DOCTOR")
    ui.field("Version", __version__)
    ui.field("Python", sys.version.split()[0])
    ui.field("Data folder", paths.DATA)
    ui.field("Settings", setup.summary(config) if config.configured else "not set up yet (run: magnum setup)")
    ui.say()

    _tool("Claude Code CLI", "claude", "optional: lets Magnum use your Claude login instead of an API key")
    _tool("Node.js (npx)", "npx", "optional: only for Cloudflare Pages hosting")
    _tool("cloudflared", "cloudflared", "optional: downloaded automatically when you pick the public link", local=paths.BIN)
    _check(_chromium_installed(), "Browser for scraping: installed",
           "Browser for scraping: not downloaded yet (happens automatically on the first live scrape)")
    _check(bool(config.api_key), "Anthropic API key: set", "Anthropic API key: not set")
    _check(bool(config.stripe_key), "Stripe test key: set", "Stripe key: not set, checkout is simulated")
    return 0


def _check(passed: bool, yes: str, no: str) -> None:
    if passed:
        ui.ok(yes)
    else:
        ui.say(f"- {no}", style=ui.DIM)


def _tool(label: str, executable: str, note: str, local: Path | None = None) -> None:
    found = shutil.which(executable) or (local and next(iter(local.glob(f"{executable}*")), None))
    _check(bool(found), f"{label}: {found}", f"{label}: not found ({note})")


def _chromium_installed() -> bool:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        return Path(playwright.chromium.executable_path).exists()


def reset() -> int:
    if not paths.DATA.exists():
        ui.say("Nothing to reset.")
        return 0
    ui.warn(f"This deletes {paths.DATA} (leads, generated templates, sites, settings).")
    try:
        answer = input("Type 'reset' to confirm: ")
    except EOFError:
        answer = ""  # nobody at the keyboard
    if answer.strip().lower() != "reset":
        ui.say("Left everything as it was.")
        return 0
    shutil.rmtree(paths.DATA)
    ui.ok("Reset. Run `magnum` to start fresh.")
    return 0
