import re
from contextlib import asynccontextmanager

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from magnum.maps import enrich, search
from magnum.maps.browser import MapsError, english
from magnum.models import Lead
from magnum.phases import scrape
from magnum.ui.console import console


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(scrape, "SAMPLE_PAUSE", (0, 0))
    monkeypatch.setattr(search, "PROFILE_PAUSE", (0, 0))


@pytest.fixture(autouse=True)
def wide_terminal(monkeypatch):
    # so long log lines are not wrapped in the captured output
    monkeypatch.setattr(console, "_width", 300)


def test_sample_leads_are_fictional_and_ready_to_build():
    leads = scrape.load_sample_leads()

    assert 35 <= len(leads) <= 45
    assert len({(lead.name, lead.city) for lead in leads}) == len(leads)
    for lead in leads:
        assert re.fullmatch(r"\(\d{3}\) 555-01\d\d", lead.phone), lead.phone
        assert lead.source == "sample" and lead.enriched
        assert lead.maps_url == "" and lead.photos == []
        assert re.fullmatch(r".+, [A-Z]{2}", lead.city)
    assert sum(lead.rating < 4 for lead in leads) >= 4, "the qualifier needs a few weak leads"


async def test_sample_replay_stops_at_the_limit(store, config):
    with console.capture() as output:
        saved = await scrape.run(store, config, sample=True, limit=6, workers=3)

    assert saved == 6
    assert len(store.leads("plumber")) == 6
    log = output.get()
    assert log.count("Sample mode") == 1
    assert "Google Maps is not contacted" in log
    assert log.count(">>> LEAD FOUND <<<") >= 6
    assert log.count("Lead saved to export queue.") == 6
    assert set(re.findall(r"\[Worker (\d+)\]", log)) <= {"1", "2", "3"}
    assert "Scrape complete. 6 new leads." in log


async def test_sample_replay_never_saves_a_lead_twice(store, config):
    total = len(scrape.load_sample_leads())
    with console.capture():
        first = await scrape.run(store, config, sample=True, limit=100)
        second = await scrape.run(store, config, sample=True, limit=100)

    assert (first, second) == (total, 0)
    assert len(store.leads("plumber")) == total


async def test_live_run_counts_only_new_leads(store, config, monkeypatch):
    seen = {}

    async def fake_find_leads(business_type, cities, *, workers, limit, headless, on_lead):
        seen.update(business_type=business_type, cities=cities, workers=workers, limit=limit)
        for name in ("Ace Plumbing", "Ace Plumbing", "Best Drains"):
            on_lead(Lead(business_type=business_type, name=name, city=cities[0], phone="(916) 555-0100"))
        return 2

    monkeypatch.setattr(scrape, "find_leads", fake_find_leads)
    with console.capture() as output:
        saved = await scrape.run(store, config, cities=["Sacramento, CA"], limit=5, workers=3)

    assert saved == 2
    assert seen == {"business_type": "plumber", "cities": ["Sacramento, CA"], "workers": 1, "limit": 5}
    assert "Starting scrape | workers=1 | cities=1 | target=5 leads" in output.get()
    assert "Scrape complete. 2 new leads." in output.get()


async def test_blocked_by_google_is_one_line_and_keeps_what_was_saved(store, config, monkeypatch):
    async def blocked_after_one(business_type, cities, *, workers, limit, headless, on_lead):
        on_lead(Lead(business_type=business_type, name="Ace Plumbing", city=cities[0], phone="(916) 555-0100"))
        raise MapsError("Google Maps is asking for a captcha.")

    monkeypatch.setattr(scrape, "find_leads", blocked_after_one)
    with console.capture() as output:
        saved = await scrape.run(store, config)

    assert saved == 1
    assert "Google Maps is asking for a captcha." in output.get()
    assert "Traceback" not in output.get()


class FakeProfile:
    """Stands in for the Playwright page that opens a business profile."""

    def __init__(self, details: dict | None):
        self.details = details
        self.url = ""
        self.opened: list[str] = []

    async def goto(self, url, **_):
        self.url = url
        self.opened.append(url)

    async def wait_for_selector(self, selector, **_):
        if selector == search.PHONE_ROW and self.details is None:
            raise PlaywrightTimeout("no phone row")

    async def evaluate(self, script, *_):
        return self.details


def new_search(limit: int = 5, already_saved: bool = False) -> tuple[search._Search, list[Lead]]:
    found: list[Lead] = []

    def on_lead(lead: Lead) -> bool:
        found.append(lead)
        return not already_saved

    return search._Search("plumber", limit, on_lead), found


CARD = {"name": "Ace Plumbing", "url": "https://www.google.com/maps/place/Ace", "phone": "(916) 555-0100"}
PROFILE = {
    "website": "",
    "phone": "(916) 555-0100",
    "address": "12 Main St, Sacramento, CA 95814",
    "rating": "4.8",
    "reviews": "1,204 reviews",
}


async def check(card: dict, profile: FakeProfile, state: search._Search) -> str:
    with console.capture() as output:
        await search._check_card(2, card, "Sacramento, CA", profile, state)
    return output.get()


async def test_card_with_a_website_is_skipped_without_opening_the_profile():
    state, found = new_search()
    profile = FakeProfile(PROFILE)

    log = await check({**CARD, "hasWebsite": True}, profile, state)

    assert found == [] and profile.opened == []
    assert "[Worker 2] Website listed on Maps for Ace Plumbing, skipping." in log


async def test_card_without_a_phone_is_skipped():
    state, found = new_search()
    profile = FakeProfile(PROFILE)

    await check({**CARD, "hasWebsite": False, "phone": ""}, profile, state)

    assert found == [] and profile.opened == []


async def test_website_on_the_profile_is_not_a_lead():
    state, found = new_search()

    log = await check({**CARD, "hasWebsite": False}, FakeProfile({**PROFILE, "website": "https://ace.example"}), state)

    assert found == [] and state.saved == 0
    assert "Opening Maps profile: Ace Plumbing" in log
    assert "LEAD FOUND" not in log


async def test_phone_and_no_website_becomes_a_lead():
    state, found = new_search()
    profile = FakeProfile(PROFILE)

    log = await check({**CARD, "hasWebsite": False}, profile, state)

    assert profile.opened == [CARD["url"] + "?hl=en"]
    assert state.saved == 1
    assert found == [
        Lead(
            business_type="plumber",
            name="Ace Plumbing",
            city="Sacramento, CA",
            phone="(916) 555-0100",
            address="12 Main St, Sacramento, CA 95814",
            rating=4.8,
            review_count=1204,
            maps_url=CARD["url"],
            source="maps",
        )
    ]
    assert "Website field is empty on Maps profile for Ace Plumbing" in log
    assert ">>> LEAD FOUND <<< Ace Plumbing | (916) 555-0100 | NO WEBSITE LISTED ON GOOGLE MAPS" in log
    assert "[Worker 2] Lead saved to export queue." in log


async def test_known_lead_is_not_counted_again():
    state, found = new_search(already_saved=True)

    log = await check({**CARD, "hasWebsite": False}, FakeProfile(PROFILE), state)

    assert len(found) == 1 and state.saved == 0
    assert "Lead saved" not in log


async def test_profile_without_a_phone_row_is_skipped():
    state, found = new_search()

    await check({**CARD, "hasWebsite": False}, FakeProfile(None), state)

    assert found == []


async def test_nothing_is_saved_once_the_limit_is_reached():
    state, found = new_search(limit=1)
    state.saved = 1

    await check({**CARD, "hasWebsite": False}, FakeProfile(PROFILE), state)

    assert found == []


def test_rating_and_review_count_parsing():
    assert search._rating("4.9") == 4.9
    assert search._rating("") == 0.0
    assert search._review_count("1,204 reviews") == 1204
    assert search._review_count("") == 0


def test_english_adds_the_language_once():
    assert english("https://maps.example/place/x") == "https://maps.example/place/x?hl=en"
    assert english("https://maps.example/place/x?a=1") == "https://maps.example/place/x?a=1&hl=en"
    assert english("https://maps.example/place/x?hl=en") == "https://maps.example/place/x?hl=en"


def test_hours_come_back_monday_first_with_plain_spaces():
    rows = [["Sunday", "Closed"], ["Monday\n(Labor Day)", "8 AM to 5 PM"], ["Tuesday", ""], ["Bogus", "9 to 5"]]

    assert enrich._week(rows) == {"Monday": "8 AM to 5 PM", "Sunday": "Closed"}


def test_reviews_prefer_good_ones_that_fit_a_card():
    raw = [
        {"name": "Ann B.", "stars": "5 stars", "text": "x" * 900},
        {"name": "Cal D.", "stars": "2 stars", "text": "Never showed up and never called back, would not hire again."},
        {"name": "Eve F.", "stars": "4 stars", "text": "Fixed the leak under the sink quickly and the price was fair."},
        {"name": "Gus H.", "stars": "5 stars", "text": "Came out the same day and replaced our water heater before dinner."},
        {"name": "", "stars": "5 stars", "text": "Anonymous praise that should not be quoted on a website."},
        {"name": "Ivy J.", "stars": "5 stars", "text": ""},
    ]

    picked = enrich._pick_reviews(raw)

    assert [review.name for review in picked] == ["Gus H.", "Eve F.", "Ann B."]
    assert [review.rating for review in picked] == [5, 4, 5]


def test_photo_urls_ask_for_the_wide_version():
    assert enrich._full_size("https://lh3.example/p/abc=w224-h298-k-no") == "https://lh3.example/p/abc=w1200"


async def test_lead_without_a_maps_url_is_enriched_without_a_browser(monkeypatch):
    def no_browser(*_, **__):
        raise AssertionError("the browser must not start for a lead with no maps_url")

    monkeypatch.setattr(enrich, "open_browser", no_browser)
    lead = Lead(business_type="plumber", name="Ace Plumbing", city="Sacramento, CA", phone="(916) 555-0100")

    assert (await enrich.enrich(lead)).enriched


async def test_browser_dying_mid_search_is_one_maps_error_line(monkeypatch):
    class ClosedContext:
        async def new_page(self):
            raise PlaywrightError("Target page, context or browser has been closed\nCall log:\n  - waiting")

    @asynccontextmanager
    async def fake_browser(headless):
        yield object()

    async def fake_context(browser):
        return ClosedContext()

    monkeypatch.setattr(search, "open_browser", fake_browser)
    monkeypatch.setattr(search, "new_context", fake_context)

    with pytest.raises(MapsError, match="stopped working: Target page, context or browser has been closed$"):
        await search.find_leads("plumber", ["Reno, NV"], on_lead=lambda lead: True)
