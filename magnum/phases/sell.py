"""Phase 6: the sales console. One lead on screen, call it, show the demo, take payment, mark it sold."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import threading
import time
import webbrowser
from dataclasses import dataclass
from typing import Callable, Iterator

from rich import box
from rich.console import Group, RenderableType
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from magnum.config import Config
from magnum.llm import extract_html
from magnum.llm.base import LLM, LLMError
from magnum.models import FOLLOW_UP, REJECTED, SELLABLE, SOLD, Lead
from magnum.payments import checkout
from magnum.phases import generate
from magnum.sites import render, rotation
from magnum.sites.hosting import Hosting, HostingError
from magnum.store import Store
from magnum.ui.console import DIM, LABEL, console, say

PAYMENT_POLL_SECONDS = 4
REDRAWS_PER_SECOND = 2
MESSAGES_SHOWN = 5
EDIT_MAX_TOKENS = 32000
HELP = "← → browse leads, ↑ ↓ select action, 1-9 quick select, Enter confirm, Esc or q back"

CLIPBOARD_COMMANDS = (
    ["clip"],
    ["pbcopy"],
    ["wl-copy"],
    ["xclip", "-selection", "clipboard"],
)

EDIT_SYSTEM = (
    "You edit one small-business website, a single self-contained HTML file. "
    "Apply the requested change and nothing else. "
    "Reply with the complete edited HTML document only: no commentary, no code fences."
)

Note = tuple[str, str]  # (text, rich style)


@dataclass
class Action:
    label: str
    hint: str
    style: str
    run: Callable[["SalesConsole", Lead], None]


def run(
    store: Store,
    config: Config,
    hosting: Hosting,
    llm: LLM | None,
    *,
    keys: Iterator[str] | None = None,
    ask: Callable[[str], str] | None = None,
) -> None:
    """Open the sales console. `keys` and `ask` replace the keyboard so tests can script a session."""
    session = SalesConsole(store, config, hosting, llm, ask or console.input)
    if not session.leads:
        say("No sites to sell yet. Run qualify and deploy first, then come back.")
        return

    stop_polling = threading.Event()
    poller = threading.Thread(target=session.poll_payments, args=(stop_polling,), daemon=True)
    with Live(
        get_renderable=session.render, console=console, screen=True, refresh_per_second=REDRAWS_PER_SECOND
    ) as live:
        session.live = live
        poller.start()
        try:
            for key in keys or read_keys():
                if key in ("esc", "q"):
                    break
                session.press(key)
                if not session.leads:
                    break
                live.refresh()
        except KeyboardInterrupt:
            pass  # ctrl+c is a normal way out of the console
        finally:
            stop_polling.set()

    if not session.leads:
        say("That was the last lead. Nothing left to sell.")
    _finish_background_work(session)


def _finish_background_work(session: SalesConsole) -> None:
    """Design generation and uploads run in threads that die with the process, so wait for them here."""
    if not session.active_jobs and not session.active_uploads:
        return
    if session.active_jobs:
        say("Claude is still generating a replacement design.")
    if session.active_uploads:
        say("The sites are still uploading to Cloudflare Pages.")
    say("Waiting for that to finish. Ctrl+C stops waiting, and work still running when Magnum exits is lost.")
    try:
        # polled, because Thread.join() ignores ctrl+c on Windows
        while session.active_jobs or session.active_uploads:
            time.sleep(0.2)
    except KeyboardInterrupt:
        return
    say(session.news)


def read_keys() -> Iterator[str]:
    """Keyboard as simple tokens: up, down, left, right, enter, esc, or the character typed."""
    import readchar

    names = {
        readchar.key.UP: "up",
        readchar.key.DOWN: "down",
        readchar.key.LEFT: "left",
        readchar.key.RIGHT: "right",
        readchar.key.ENTER: "enter",
        "\r": "enter",
        "\n": "enter",
    }
    while True:
        pressed = readchar.readkey()
        if pressed in names:
            yield names[pressed]
        elif pressed.startswith("\x1b"):
            # on macOS and Linux a lone Esc arrives glued to the next key
            yield "esc"
        else:
            yield pressed


def copy_to_clipboard(text: str) -> bool:
    """Best effort with whatever the OS ships. False when there is no clipboard tool."""
    for command in CLIPBOARD_COMMANDS:
        tool = shutil.which(command[0])
        if not tool:
            continue
        try:
            subprocess.run(
                [tool, *command[1:]],
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        return True
    return False


def edited_page(reply: str, original: str) -> str | None:
    """The edited page from a model reply, or None when the reply is not a whole page."""
    try:
        html = extract_html(reply)
    except LLMError:
        return None
    # a reply much shorter than the page is a summary or a cut-off answer, not an edit
    if len(html) < len(original) // 2:
        return None
    return html


def dollars(cents: int) -> str:
    return f"${cents / 100:,.2f}".removesuffix(".00")


class SalesConsole:
    def __init__(self, store: Store, config: Config, hosting: Hosting, llm: LLM | None, ask: Callable[[str], str]):
        self.store = store
        self.config = config
        self.hosting = hosting
        self.llm = llm
        self.ask = ask
        self.live: Live | None = None
        self.leads: list[Lead] = []
        self.index = 0
        self.selected = 0
        self.notes: list[Note] = []
        self.jobs: list[threading.Thread] = []  # replacement designs being generated
        self.uploads: list[threading.Thread] = []
        self._upload_turn = threading.Lock()
        self.news = ""  # the latest word from a background thread, shown under the counter
        self.reload()

    @property
    def lead(self) -> Lead:
        return self.leads[self.index]

    def _on_screen(self) -> Lead | None:
        """The current lead for the redraw and poller threads, which can run in the middle of a reload."""
        leads = self.leads
        if not leads:
            return None
        return leads[min(self.index, len(leads) - 1)]

    @property
    def active_jobs(self) -> int:
        return sum(job.is_alive() for job in self.jobs)

    @property
    def active_uploads(self) -> int:
        return sum(upload.is_alive() for upload in self.uploads)

    def reload(self) -> None:
        sellable = self.store.leads(self.config.business_type, SELLABLE)
        self.leads = [lead for lead in sellable if lead.slug]
        self.index = min(self.index, max(len(self.leads) - 1, 0))

    def note(self, text: str, style: str = "") -> None:
        self.notes.append((text, style))

    # input

    def press(self, key: str) -> None:
        if key in ("left", "right"):
            step = 1 if key == "right" else -1
            self.index = (self.index + step) % len(self.leads)
            self.selected = 0
            self.notes = []
        elif key in ("up", "down"):
            step = 1 if key == "down" else -1
            self.selected = (self.selected + step) % len(ACTIONS)
        elif key.isdigit() and 1 <= int(key) <= len(ACTIONS):
            self.selected = int(key) - 1
        elif key == "enter":
            self.notes = []
            ACTIONS[self.selected].run(self, self.lead)
            self.reload()

    def prompt(self, question: str) -> str:
        """One line of text from the user. The live screen steps aside while they type."""
        if self.live:
            self.live.stop()
        try:
            return self.ask(f"{question}: ").strip()
        except (KeyboardInterrupt, EOFError):
            return ""
        finally:
            if self.live:
                self.live.start()

    # actions

    def call(self, lead: Lead) -> None:
        # the OS hands tel: links to whatever dialer is registered (OpenPhone, FaceTime, Phone Link)
        if webbrowser.open(f"tel:{lead.phone_digits}"):
            self.note(f"Dialing {lead.phone} with your default calling app.")
        else:
            self.note(f"No app took the call. Dial {lead.phone} yourself.", "yellow")

    def open_demo(self, lead: Lead) -> None:
        url = self.hosting.url_for(lead)
        webbrowser.open(url)
        self.note(f"Opened {url}")

    def open_maps(self, lead: Lead) -> None:
        if not lead.maps_url:
            self.note("This lead has no Google Maps listing (sample leads are fictional).", "yellow")
            return
        webbrowser.open(lead.maps_url)
        self.note("Opened the Google Maps listing.")

    def create_payment_link(self, lead: Lead) -> None:
        if lead.payment_url:
            self.note(f"This lead already has a payment link: {lead.payment_url}")
        else:
            try:
                url, ref = checkout.create_payment_link(lead, self.config, self.hosting)
            except checkout.CheckoutError as error:
                self.note(str(error), "red")
                return
            self.store.update_lead(lead.id, payment_url=url, payment_ref=ref)
            lead.payment_url = url
            kind = "Stripe test mode" if self.config.stripe_key else "simulated checkout, no Stripe key set"
            self.note(f"Payment link created ({kind}).", "green")
        if copy_to_clipboard(lead.payment_url):
            self.note("Copied to the clipboard.")

    def mark_sold(self, lead: Lead) -> None:
        self.store.update_lead(lead.id, status=SOLD)
        moved = rotation.on_sale(self.store, lead)
        self.note(f"Sold: {lead.name}.", "green")
        self.note(self._rotation_summary(lead, moved))
        if moved:
            self._republish()
        if self.llm is not None:
            self._start_replacement_design()
            self.note("Claude is generating a replacement design in the background.")

    def _rotation_summary(self, lead: Lead, moved: list[Lead]) -> str:
        owned = f'Design "{lead.template}" is now theirs alone'
        if moved:
            sites = "1 other site" if len(moved) == 1 else f"{len(moved)} other sites"
            return f'{owned}; {sites} moved to "{moved[0].template}".'
        if self.store.templates(lead.business_type):
            return f"{owned}; no other site was using it."
        return f"{owned}, but no other design is ready, so the remaining sites keep it for now."

    def _start_replacement_design(self) -> None:
        job = threading.Thread(target=self._generate_replacement_design, daemon=True)
        self.jobs.append(job)
        job.start()

    def _generate_replacement_design(self) -> None:
        try:
            # the generate phase logs to the console, which would print over the panels
            with console.capture():
                made = asyncio.run(generate.run(self.store, self.config, self.llm, count=1))
        except Exception as error:  # a failed background job must not take the console down
            self.news = f"Replacement design failed: {error}"
            return
        if made:
            self.news = f'New design "{made[0].name}" is ready.'
        else:
            self.news = "Claude did not produce a usable replacement design."

    def _republish(self) -> None:
        """Cloudflare Pages serves an uploaded copy that goes stale; local and tunnel serve the folder itself."""
        if self.config.hosting != "cloudflare":
            return
        self.news = "Uploading the changed sites to Cloudflare Pages..."
        upload = threading.Thread(target=self._upload_sites, daemon=True)
        self.uploads.append(upload)
        upload.start()

    def _upload_sites(self) -> None:
        # one at a time: whichever runs last starts after every change and uploads all of them
        with self._upload_turn:
            try:
                with console.capture():  # hosting warnings would print over the panels
                    self.hosting.publish()
            except HostingError as error:
                self.news = f"Cloudflare Pages upload failed: {error}"
            else:
                self.news = "Cloudflare Pages has the latest sites."

    def mark_rejected(self, lead: Lead) -> None:
        self.store.update_lead(lead.id, status=REJECTED)
        self.note(f"Rejected: {lead.name}.", "red")

    def mark_follow_up(self, lead: Lead) -> None:
        note = self.prompt("Follow-up note (what to remember for the next call)")
        self.store.update_lead(lead.id, status=FOLLOW_UP, notes=note or lead.notes)
        self.note(f"Follow-up saved for {lead.name}.", "blue")

    def edit_site(self, lead: Lead) -> None:
        if self.llm is None:
            self.note("Editing needs Claude. Connect it in setup (API key or Claude Code login).", "yellow")
            return
        instruction = self.prompt("What should Claude change on this site")
        if not instruction:
            self.note("No instruction given, nothing changed.")
            return

        original = render.read_site(lead)
        self.note(f"Claude is editing the site: {instruction}", "magenta")
        if self.live:
            self.live.refresh()
        prompt = f"Change requested: {instruction}\n\nCurrent page:\n\n{original}"
        try:
            reply = asyncio.run(
                self.llm.complete(prompt, system=EDIT_SYSTEM, tier="smart", max_tokens=EDIT_MAX_TOKENS)
            )
        except LLMError as error:
            self.note(f"Claude could not edit the site: {error}", "red")
            return

        html = edited_page(reply, original)
        if html is None:
            self.note("Claude did not return a complete page, so the site was left as it was.", "red")
            return
        render.edit_site(lead, html)
        self.note("Site updated. Open the demo to see it.", "green")
        self._republish()

    def read_messages(self, lead: Lead) -> None:
        messages = self.store.messages(lead.slug)
        if not messages:
            self.note("No contact form messages for this site yet.")
            return
        for message in messages[:MESSAGES_SHOWN]:
            sender = " ".join(part for part in (message.name, f"<{message.email}>", message.phone) if part)
            self.note(f"[{message.created_at.replace('T', ' ')}] {sender}", LABEL)
            self.note(f"  {message.message}")
        if len(messages) > MESSAGES_SHOWN:
            self.note(f"...and {len(messages) - MESSAGES_SHOWN} older.", DIM)

    # payment status

    def poll_payments(self, stop: threading.Event) -> None:
        """Runs in its own thread so a slow Stripe call never blocks the keyboard."""
        while not stop.wait(PAYMENT_POLL_SECONDS):
            current = self._on_screen()
            lead = self.store.get_lead(current.id) if current else None
            if lead is None or lead.paid or not lead.payment_ref:
                continue
            try:
                checkout.is_paid(lead, self.config, self.store)
            except checkout.CheckoutError as error:
                self.news = f"Payment status check failed: {error}"

    # drawing

    def render(self) -> RenderableType:
        current = self._on_screen()
        if current is None:
            return Text("No leads left.")
        # read it again so a payment or a contact form message shows up without a key press
        lead = self.store.get_lead(current.id) or current
        parts: list[RenderableType] = [self._lead_panel(lead), self._actions_panel()]
        jobs = self.active_jobs
        parts.append(Text(f"Active agentic processes: {jobs}", style="bold" if jobs else DIM))
        if self.news:
            parts.append(Text(self.news, style=DIM))
        parts.append(Text(HELP, style=DIM))
        if self.notes:
            parts.append(Text())
            parts.extend(Text(text, style=style) for text, style in self.notes)
        return Group(*parts)

    def _lead_panel(self, lead: Lead) -> Panel:
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style=LABEL, no_wrap=True)
        grid.add_column(overflow="fold")
        for label, value in self._lead_rows(lead):
            grid.add_row(f"{label}:", value)
        title = Text(f"[{lead.business_type.title()}] Lead #{self.index + 1} of {len(self.leads)}")
        return Panel(grid, title=title, box=box.ROUNDED, padding=(0, 3))

    def _lead_rows(self, lead: Lead) -> list[tuple[str, Text]]:
        score = Text("not scored") if lead.score is None else Text(str(lead.score), style="bold")
        if lead.reason:
            score.append(f"  {lead.reason}", style=DIM)

        others_ready = [t for t in self.store.templates(lead.business_type) if t.name != lead.template]
        design = Text(lead.template or "none")
        design.append(f"   ({len(others_ready)} more ready)", style=DIM)

        payment_link = Text(lead.payment_url) if lead.payment_url else Text("not created yet", style=DIM)
        if lead.paid:
            setup_fee = Text("Paid", style="bold green")
        else:
            setup_fee = Text("Pending", style="yellow")
        setup_fee.append(
            f"   {dollars(self.config.setup_fee_cents)} now, then {dollars(self.config.monthly_cents)}/month"
            f" after {checkout.TRIAL_DAYS} days",
            style=DIM,
        )

        count = len(self.store.messages(lead.slug))
        messages = Text(f"{count} from the contact form") if count else Text("none", style=DIM)

        rows = [
            ("Business", Text(lead.name, style="bold")),
            ("City", Text(lead.city)),
            ("Rating", Text(f"{lead.rating:.1f} ({lead.review_count} reviews)")),
            ("Phone", Text(lead.phone)),
            ("Score", score),
            ("Demo URL", Text(self.hosting.url_for(lead))),
            ("Design", design),
            ("Payment link", payment_link),
            ("Setup fee", setup_fee),
            ("Messages", messages),
        ]
        if lead.status == FOLLOW_UP:
            rows.append(("Follow-up", Text(lead.notes or "no note", style="blue")))
        return rows

    def _actions_panel(self) -> Panel:
        grid = Table.grid(padding=(0, 2))
        grid.add_column(no_wrap=True)
        grid.add_column(no_wrap=True)
        grid.add_column(style=DIM)
        for number, action in enumerate(ACTIONS, start=1):
            chosen = number - 1 == self.selected
            grid.add_row(
                Text(f"[{number}]", style=action.style),
                Text(action.label, style=action.style),
                action.hint,
                style="reverse" if chosen else "",
            )
        return Panel(grid, title="Actions (↑/↓ select, Enter confirm)", box=box.ROUNDED, padding=(0, 1))


ACTIONS = [
    Action("Call", "tel: link, opens the OS dialer / softphone", "", SalesConsole.call),
    Action("Open demo site", "", "", SalesConsole.open_demo),
    Action("Open Google Maps listing", "", "", SalesConsole.open_maps),
    Action("Create payment link", "copies it to the clipboard too", "", SalesConsole.create_payment_link),
    Action("Mark as Sold", "retires the design for everyone else", "green", SalesConsole.mark_sold),
    Action("Mark as Rejected", "", "red", SalesConsole.mark_rejected),
    Action("Mark as Follow-up", "asks for a one-line note", "blue", SalesConsole.mark_follow_up),
    Action(
        "Edit site with Claude",
        "one-line instruction, Claude edits this lead's HTML",
        "magenta",
        SalesConsole.edit_site,
    ),
    Action("Read contact form messages", "", "", SalesConsole.read_messages),
]
