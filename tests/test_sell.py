import io
import threading
import time
from types import SimpleNamespace

import pytest
from rich.console import Console

from magnum.llm.base import LLMError
from magnum.models import FOLLOW_UP, QUALIFIED, REJECTED, SOLD, Lead, Message, Template
from magnum.phases import sell
from magnum.sites import rotation
from magnum.sites.hosting import HostingError
from magnum.ui import console as ui

PAGE = "<!doctype html><html><body><h1>Harbor Plumbing</h1>" + "<p>Drain cleaning and repairs.</p>" * 20 + "</body></html>"


class FakeHosting:
    local_url = "http://localhost:8787"
    public_url = "https://demo.example.test"

    def url_for(self, lead, public=True):
        return f"{self.public_url if public else self.local_url}/{lead.slug}/"


class PagesHosting(FakeHosting):
    """Cloudflare Pages: what is public is whatever was uploaded last."""

    def __init__(self, error=None):
        self.error = error
        self.uploads = 0

    def publish(self):
        if self.error:
            raise self.error
        self.uploads += 1
        return self.public_url


class FakeLLM:
    name = "fake"

    def __init__(self, reply="", error=None):
        self.reply = reply
        self.error = error
        self.calls = []

    async def complete(self, prompt, **options):
        self.calls.append((prompt, options))
        if self.error:
            raise self.error
        return self.reply


@pytest.fixture
def desk(store, config, monkeypatch):
    """Three leads with sites on the "harbor" design, a second design ready, and every side effect recorded."""
    for name in ("harbor", "copper"):
        store.add_template(Template("plumber", name, f"/templates/{name}"))
    for name, score in (("Alder Plumbing", 95), ("Birch Plumbing", 90), ("Cedar Plumbing", 85)):
        slug = name.lower().replace(" ", "-")
        lead = Lead("plumber", name, "Tacoma, WA", "(253) 555-0142", rating=4.8, review_count=112)
        lead.status, lead.score, lead.reason = QUALIFIED, score, "strong reviews, no site"
        lead.template, lead.slug = "harbor", slug
        store.add_lead(lead)

    pages = {lead.slug: PAGE for lead in store.leads("plumber")}
    rebuilt = []
    render = SimpleNamespace(
        read_site=lambda lead: pages[lead.slug],
        edit_site=lambda lead, html: pages.__setitem__(lead.slug, html),
    )
    monkeypatch.setattr(sell, "render", render)
    monkeypatch.setattr(rotation, "build_site", lambda lead, template: rebuilt.append((lead.slug, template.name)))

    opened, copied = [], []
    monkeypatch.setattr(sell.webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(sell, "copy_to_clipboard", lambda text: copied.append(text) or True)
    screen = Console(record=True, width=110, file=io.StringIO(), force_terminal=True)
    monkeypatch.setattr(sell, "console", screen)
    monkeypatch.setattr("magnum.ui.console.console", screen)
    monkeypatch.delenv("STRIPE_API_KEY", raising=False)

    return SimpleNamespace(
        store=store, config=config, hosting=FakeHosting(), pages=pages, rebuilt=rebuilt,
        opened=opened, copied=copied, screen=screen,
    )


def open_console(desk, llm=None, ask=None) -> sell.SalesConsole:
    return sell.SalesConsole(desk.store, desk.config, desk.hosting, llm, ask or (lambda question: ""))


def shown(desk, session) -> str:
    desk.screen.print(session.render())
    return desk.screen.export_text()


def lead_named(desk, name: str) -> Lead:
    return next(lead for lead in desk.store.leads("plumber") if lead.name == name)


def test_scripted_session_browses_takes_payment_and_sells(desk):
    seen = {}

    def keys():
        yield from ("right", "left")
        yield from ("4", "enter")
        seen["after_link"] = lead_named(desk, "Alder Plumbing")
        yield from ("down", "enter")
        yield "esc"
        raise AssertionError("the console kept reading keys after Esc")

    sell.run(desk.store, desk.config, desk.hosting, None, keys=keys())

    link = seen["after_link"]
    assert link.payment_url == f"http://localhost:8787/checkout/{link.payment_ref}"
    assert desk.copied == [link.payment_url]

    assert lead_named(desk, "Alder Plumbing").status == SOLD
    assert sorted(desk.rebuilt) == [("birch-plumbing", "copper"), ("cedar-plumbing", "copper")]
    assert lead_named(desk, "Birch Plumbing").template == "copper"
    assert lead_named(desk, "Cedar Plumbing").template == "copper"
    retired = desk.store.templates("plumber", "retired")
    assert [(t.name, t.sold_to) for t in retired] == [("harbor", "Alder Plumbing")]


def test_sale_summary_says_what_moved_and_the_sold_lead_leaves_the_list(desk):
    session = open_console(desk)

    session.press("5")
    session.press("enter")

    assert [lead.name for lead in session.leads] == ["Birch Plumbing", "Cedar Plumbing"]
    text = shown(desk, session)
    assert "Sold: Alder Plumbing." in text
    assert 'Design "harbor" is now theirs alone; 2 other sites moved to "copper".' in text
    assert "Lead #1 of 2" in text


def test_arrows_wrap_around_leads_and_actions(desk):
    session = open_console(desk)

    session.press("left")
    assert session.lead.name == "Cedar Plumbing"
    session.press("right")
    assert session.lead.name == "Alder Plumbing"
    session.press("up")
    assert session.selected == len(sell.ACTIONS) - 1
    session.press("down")
    assert session.selected == 0


def test_panel_shows_the_lead_and_all_nine_actions(desk):
    desk.store.add_message(Message("alder-plumbing", "Dana", "dana@example.test", "", "Do you fix water heaters?"))
    text = shown(desk, open_console(desk))

    assert "[Plumber] Lead #1 of 3" in text
    assert "Alder Plumbing" in text
    assert "4.8 (112 reviews)" in text
    assert "95  strong reviews, no site" in text
    assert "https://demo.example.test/alder-plumbing/" in text
    assert "harbor   (1 more ready)" in text
    assert "Pending" in text
    assert "1 from the contact form" in text
    assert "Active agentic processes: 0" in text
    for number, action in enumerate(sell.ACTIONS, start=1):
        assert f"[{number}]  {action.label}" in text
    assert len(sell.ACTIONS) == 9


def test_payment_made_while_the_console_is_open_shows_as_paid_on_the_next_redraw(desk):
    session = open_console(desk)
    session.press("4")
    session.press("enter")
    assert "Pending" in shown(desk, session)

    # what the local server does when the simulated checkout is paid
    paying = desk.store.lead_by_payment_ref(session.lead.payment_ref)
    desk.store.update_lead(paying.id, paid=True)

    assert "Paid" in shown(desk, session)


def test_payment_link_is_created_once_and_copied_again_after(desk):
    session = open_console(desk)
    session.press("4")
    session.press("enter")
    first = session.lead.payment_url

    session.press("enter")

    assert session.lead.payment_url == first
    assert desk.copied == [first, first]
    assert "already has a payment link" in shown(desk, session)


def test_live_stripe_key_is_reported_in_the_console_not_raised(desk):
    desk.config.stripe_api_key = "sk_live_abc123"
    session = open_console(desk)

    session.press("4")
    session.press("enter")

    assert session.lead.payment_url == ""
    assert "only takes Stripe test keys" in shown(desk, session)


def test_poller_asks_about_the_current_lead_only_while_a_link_is_unpaid(desk, monkeypatch):
    session = open_console(desk)
    asked = []
    stop = threading.Event()

    def fake_is_paid(lead, config, store):
        asked.append(lead.name)
        store.update_lead(lead.id, paid=True)
        stop.set()
        return True

    monkeypatch.setattr(sell, "PAYMENT_POLL_SECONDS", 0.01)
    monkeypatch.setattr(sell.checkout, "is_paid", fake_is_paid)
    desk.store.update_lead(session.lead.id, payment_url="https://buy.stripe.com/test_abc", payment_ref="plink_1")

    poller = threading.Thread(target=session.poll_payments, args=(stop,))
    poller.start()
    poller.join(timeout=5)

    assert not poller.is_alive()
    assert asked == ["Alder Plumbing"]
    assert "Paid" in shown(desk, session)


def test_call_opens_a_tel_link_and_shows_the_number(desk):
    session = open_console(desk)

    session.press("1")
    session.press("enter")

    assert desk.opened == ["tel:2535550142"]
    assert "(253) 555-0142" in shown(desk, session)


def test_open_demo_uses_the_public_url_and_sample_leads_have_no_maps_listing(desk):
    session = open_console(desk)

    session.press("2")
    session.press("enter")
    session.press("3")
    session.press("enter")

    assert desk.opened == ["https://demo.example.test/alder-plumbing/"]
    assert "no Google Maps listing" in shown(desk, session)


def test_rejected_lead_leaves_and_follow_up_keeps_its_note(desk):
    questions = []

    def ask(question):
        questions.append(question)
        return "call back Tuesday after 3"

    session = open_console(desk, ask=ask)
    session.press("6")
    session.press("enter")
    assert lead_named(desk, "Alder Plumbing").status == REJECTED
    assert session.lead.name == "Birch Plumbing"

    session.press("7")
    session.press("enter")

    birch = lead_named(desk, "Birch Plumbing")
    assert (birch.status, birch.notes) == (FOLLOW_UP, "call back Tuesday after 3")
    assert len(questions) == 1
    assert session.lead.name == "Birch Plumbing"
    assert "call back Tuesday after 3" in shown(desk, session)


def test_claude_edit_saves_the_returned_page(desk):
    edited = PAGE.replace("Drain cleaning", "Emergency drain cleaning")
    llm = FakeLLM(reply=f"```html\n{edited}\n```")
    session = open_console(desk, llm=llm, ask=lambda question: "say emergency drain cleaning")

    session.press("8")
    session.press("enter")

    assert desk.pages["alder-plumbing"].strip() == edited
    prompt, options = llm.calls[0]
    assert "say emergency drain cleaning" in prompt and PAGE in prompt
    assert options["tier"] == "smart"


@pytest.mark.parametrize("reply", ["Done! I updated the heading.", "<html><body>short</body></html>", PAGE[:-20]])
def test_claude_reply_that_is_not_a_whole_page_is_not_saved(desk, reply):
    session = open_console(desk, llm=FakeLLM(reply=reply), ask=lambda question: "make it blue")

    session.press("8")
    session.press("enter")

    assert desk.pages["alder-plumbing"] == PAGE
    assert "did not return a complete page" in shown(desk, session)


def test_claude_edit_failure_and_missing_claude_are_explained(desk):
    failing = open_console(desk, llm=FakeLLM(error=LLMError("rate limited")), ask=lambda question: "make it blue")
    failing.press("8")
    failing.press("enter")
    assert "Claude could not edit the site: rate limited" in shown(desk, failing)

    without = open_console(desk, llm=None)
    without.press("8")
    without.press("enter")
    assert "Editing needs Claude" in shown(desk, without)
    assert desk.pages["alder-plumbing"] == PAGE


def test_messages_are_listed_newest_first(desk):
    desk.store.add_message(Message("alder-plumbing", "Dana", "dana@example.test", "555-0101", "Do you fix water heaters?"))
    desk.store.add_message(Message("alder-plumbing", "Lee", "lee@example.test", "", "Need a quote for a repipe."))
    session = open_console(desk)

    session.press("9")
    session.press("enter")

    text = shown(desk, session)
    assert "2 from the contact form" in text
    assert text.index("Need a quote for a repipe.") < text.index("Do you fix water heaters?")
    assert "Dana <dana@example.test> 555-0101" in text


def test_sale_with_claude_generates_a_replacement_design_in_the_background(desk, monkeypatch):
    release = threading.Event()
    llm = FakeLLM()

    async def generate(store, config, given_llm, *, count=1):
        assert given_llm is llm and count == 1
        release.wait(timeout=5)
        return [store.add_template(Template("plumber", "ember", "/templates/ember", origin="ai"))]

    monkeypatch.setattr(sell.generate, "run", generate)
    session = open_console(desk, llm=llm)

    session.press("5")
    session.press("enter")

    assert session.active_jobs == 1
    assert "Active agentic processes: 1" in shown(desk, session)
    release.set()
    session.jobs[0].join(timeout=5)
    assert session.active_jobs == 0
    text = shown(desk, session)
    assert 'New design "ember" is ready.' in text
    assert "copper   (1 more ready)" in text


def test_failed_background_generation_is_reported_under_the_counter(desk, monkeypatch):
    async def generate(store, config, llm, *, count=1):
        raise LLMError("credit balance too low")

    monkeypatch.setattr(sell.generate, "run", generate)
    session = open_console(desk, llm=FakeLLM())

    session.press("5")
    session.press("enter")
    session.jobs[0].join(timeout=5)

    assert "Replacement design failed: credit balance too low" in shown(desk, session)


def test_no_sites_yet_says_what_to_run_first(desk):
    for lead in desk.store.leads("plumber"):
        desk.store.update_lead(lead.id, slug="")

    sell.run(desk.store, desk.config, desk.hosting, None, keys=iter(()))

    assert "Run qualify and deploy first" in desk.screen.export_text()


def test_selling_the_last_lead_and_ctrl_c_both_leave_cleanly(desk):
    for name in ("Birch Plumbing", "Cedar Plumbing"):
        desk.store.update_lead(lead_named(desk, name).id, status=REJECTED)

    sell.run(desk.store, desk.config, desk.hosting, None, keys=iter(("5", "enter", "9", "enter")))
    assert "That was the last lead" in desk.screen.export_text()

    desk.store.update_lead(lead_named(desk, "Cedar Plumbing").id, status=QUALIFIED)

    def interrupted():
        yield "down"
        raise KeyboardInterrupt

    sell.run(desk.store, desk.config, desk.hosting, None, keys=interrupted())


def test_prompt_pauses_the_live_screen_and_ctrl_c_cancels_it(desk):
    def ask(question):
        raise KeyboardInterrupt

    sell.run(desk.store, desk.config, desk.hosting, None, keys=iter(("7", "enter", "right", "esc")), ask=ask)

    alder = lead_named(desk, "Alder Plumbing")
    assert (alder.status, alder.notes) == (FOLLOW_UP, "")


def test_keyboard_reader_maps_keys_to_tokens(monkeypatch):
    import readchar

    typed = iter([readchar.key.UP, readchar.key.DOWN, readchar.key.LEFT, readchar.key.RIGHT, "\r", "5", "\x1bx", "q"])
    monkeypatch.setattr(readchar, "readkey", lambda: next(typed))

    keys = sell.read_keys()

    assert [next(keys) for _ in range(8)] == ["up", "down", "left", "right", "enter", "5", "esc", "q"]


def test_clipboard_is_a_silent_no_op_without_a_tool(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(sell.shutil, "which", lambda name: None)

    assert sell.copy_to_clipboard("https://example.test") is False


def test_cloudflare_copy_is_uploaded_again_after_an_edit_and_after_a_sale_moves_sites(desk):
    desk.config.hosting = "cloudflare"
    desk.hosting = PagesHosting()
    edited = PAGE.replace("Drain cleaning", "Emergency drain cleaning")

    editing = open_console(desk, llm=FakeLLM(reply=edited), ask=lambda question: "say emergency")
    editing.press("8")
    editing.press("enter")
    editing.uploads[-1].join(timeout=5)
    assert desk.hosting.uploads == 1
    assert "Cloudflare Pages has the latest sites." in shown(desk, editing)

    selling = open_console(desk)
    selling.press("5")
    selling.press("enter")
    selling.uploads[-1].join(timeout=5)
    assert desk.hosting.uploads == 2


def test_failed_cloudflare_upload_is_one_line_under_the_counter(desk):
    desk.config.hosting = "cloudflare"
    desk.hosting = PagesHosting(error=HostingError("wrangler pages deploy failed: Not logged in."))
    session = open_console(desk)

    session.press("5")
    session.press("enter")
    session.uploads[-1].join(timeout=5)

    assert "Cloudflare Pages upload failed: wrangler pages deploy failed: Not logged in." in shown(desk, session)


def test_local_and_tunnel_hosting_serve_the_folder_so_nothing_is_uploaded(desk):
    desk.hosting = PagesHosting()
    for mode in ("local", "tunnel"):
        desk.config.hosting = mode
        session = open_console(desk)
        session.press("5")
        session.press("enter")
        assert session.uploads == []
    assert desk.hosting.uploads == 0


def test_leaving_the_console_waits_for_the_replacement_design(desk, monkeypatch):
    async def generate(store, config, llm, *, count=1):
        time.sleep(0.3)
        return [store.add_template(Template("plumber", "ember", "/templates/ember", origin="ai"))]

    monkeypatch.setattr(sell.generate, "run", generate)

    sell.run(desk.store, desk.config, desk.hosting, FakeLLM(), keys=iter(("5", "enter", "esc")))

    assert [t.name for t in desk.store.templates("plumber")] == ["copper", "ember"]
    text = desk.screen.export_text()
    assert "still generating a replacement design" in text
    assert 'New design "ember" is ready.' in text


def test_background_heartbeat_does_not_take_over_the_console_screen(desk):
    """A nested live line used to break the console as soon as a prompt paused and resumed the screen."""
    from rich.live import Live

    with Live("panels", console=desk.screen, auto_refresh=False) as live:

        def background_job():
            with ui.Heartbeat("GENERATE", "Designing template 1 of 1"):
                live.stop()
                live.start()

        job = threading.Thread(target=background_job)
        job.start()
        job.join(timeout=5)
        live.refresh()
