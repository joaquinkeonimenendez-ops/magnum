"""Google Maps search: find businesses that list a phone number and no website."""

from __future__ import annotations

import asyncio
import random
import re
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import quote_plus

from playwright.async_api import BrowserContext, Page
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from magnum.maps.browser import MapsError, first_line, goto_maps, new_context, open_browser
from magnum.models import Lead
from magnum.ui.console import DIM, FOUND, SAVED, worker

SEARCH_URL = "https://www.google.com/maps/search/"
FEED = 'div[role="feed"]'
CARD = 'div[role="feed"] div[role="article"]'
PHONE_ROW = '[data-item-id^="phone:tel:"]'

# seconds to wait before each profile visit, so a run looks like a person clicking around
PROFILE_PAUSE = (1.0, 2.5)
MORE_RESULTS_TIMEOUT_MS = 7_000
PHONE_ROW_TIMEOUT_MS = 5_000

READ_CARDS = """
selector => [...document.querySelectorAll(selector)].map(card => ({
    name: card.querySelector('.qBF1Pd')?.innerText.trim() ?? '',
    url: (card.querySelector('a.hfpxzc')?.href ?? '').split('?')[0],
    phone: card.querySelector('.UsdlK')?.innerText.trim() ?? '',
    hasWebsite: card.querySelector('a[data-value="Website"]') !== null,
}))
"""

SCROLL_FEED = """
([feed, card]) => {
    const list = document.querySelector(feed);
    list.scrollTop = list.scrollHeight;
    const cards = document.querySelectorAll(card);
    if (cards.length) cards[cards.length - 1].scrollIntoView();
}
"""

READ_PROFILE = """
() => {
    const label = (selector, prefix) =>
        (document.querySelector(selector)?.getAttribute('aria-label') ?? '').replace(prefix, '').trim();
    const summary = document.querySelector('div.F7nice');
    return {
        website: document.querySelector('a[data-item-id="authority"]')?.href ?? '',
        phone: label('[data-item-id^="phone:tel:"]', 'Phone:'),
        address: label('[data-item-id="address"]', 'Address:'),
        rating: summary?.querySelector('span[aria-hidden="true"]')?.innerText ?? '',
        reviews: summary?.querySelector('[aria-label*="review"]')?.getAttribute('aria-label') ?? '',
    };
}
"""


@dataclass
class _Search:
    """What the worker pages share during one run."""

    business_type: str
    limit: int
    on_lead: Callable[[Lead], bool]
    cities: asyncio.Queue[str] = field(default_factory=asyncio.Queue)
    seen: set[str] = field(default_factory=set)  # maps urls, so two workers never open the same profile
    saved: int = 0

    @property
    def full(self) -> bool:
        return self.saved >= self.limit


async def find_leads(
    business_type: str,
    cities: list[str],
    *,
    workers: int = 3,
    limit: int = 20,
    headless: bool = True,
    on_lead: Callable[[Lead], bool],
) -> int:
    """Search every city and pass each no-website business to on_lead. Returns how many it saved."""
    search = _Search(business_type, limit, on_lead)
    for city in cities:
        search.cities.put_nowait(city)

    async with open_browser(headless) as browser:
        context = await new_context(browser)
        count = max(1, min(workers, len(cities)))
        tasks = [asyncio.create_task(_work(n, context, search)) for n in range(1, count + 1)]
        try:
            await asyncio.gather(*tasks)
        except PlaywrightError as error:
            # the browser was closed, a page crashed, or Maps changed under us
            raise MapsError(f"The Maps browser stopped working: {first_line(error)}") from error
        finally:
            # one worker hitting a captcha stops the others too
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    return search.saved


async def _work(worker_id: int, context: BrowserContext, search: _Search) -> None:
    results = await context.new_page()
    profile = await context.new_page()
    while not search.full and not search.cities.empty():
        await _search_city(worker_id, search.cities.get_nowait(), results, profile, search)


async def _search_city(worker_id: int, city: str, results: Page, profile: Page, search: _Search) -> None:
    query = f"{search.business_type} in {city}"
    worker(worker_id, f"Requesting Google Maps results for {query}...")
    await goto_maps(results, SEARCH_URL + quote_plus(query))
    try:
        await results.wait_for_selector(FEED)
    except PlaywrightTimeout:
        worker(worker_id, f"No result list on Maps for {query}, moving on.", DIM)
        return

    while not search.full:
        cards = await results.evaluate(READ_CARDS, CARD)
        for card in cards:
            if search.full:
                return
            if not card["name"] or not card["url"] or card["url"] in search.seen:
                continue
            search.seen.add(card["url"])
            await _check_card(worker_id, card, city, profile, search)
        if not await _load_more(results, len(cards)):
            return


async def _load_more(results: Page, shown: int) -> bool:
    """Scroll the result list. False when Maps has nothing more for this search."""
    await results.evaluate(SCROLL_FEED, [FEED, CARD])
    try:
        await results.wait_for_function(
            "([selector, shown]) => document.querySelectorAll(selector).length > shown",
            arg=[CARD, shown],
            timeout=MORE_RESULTS_TIMEOUT_MS,
        )
    except PlaywrightTimeout:
        return False
    return True


async def _check_card(worker_id: int, card: dict, city: str, profile: Page, search: _Search) -> None:
    name = card["name"]
    worker(worker_id, f"Parsing Maps result card: {name}")
    if card["hasWebsite"]:
        worker(worker_id, f"Website listed on Maps for {name}, skipping.", DIM)
        return
    if not card["phone"]:
        worker(worker_id, f"No phone number on Maps for {name}, skipping.", DIM)
        return

    # the card can hide a website the full profile shows, so the profile decides
    details = await _read_profile(worker_id, card, profile)
    if details is None or search.full:
        return
    if details["website"]:
        worker(worker_id, f"Website listed on Maps for {name}, skipping.", DIM)
        return
    worker(worker_id, f"Website field is empty on Maps profile for {name}", DIM)

    lead = Lead(
        business_type=search.business_type,
        name=name,
        city=city,
        phone=details["phone"],
        address=details["address"],
        rating=_rating(details["rating"]),
        review_count=_review_count(details["reviews"]),
        maps_url=card["url"],
        source="maps",
    )
    worker(worker_id, f">>> LEAD FOUND <<< {name} | {lead.phone} | NO WEBSITE LISTED ON GOOGLE MAPS", FOUND)
    if search.on_lead(lead):
        search.saved += 1
        worker(worker_id, "Lead saved to export queue.", SAVED)
    else:
        worker(worker_id, f"{name} is already saved, skipping.", DIM)


async def _read_profile(worker_id: int, card: dict, profile: Page) -> dict | None:
    """Open the business profile and read its contact rows. None when it has no phone or did not load."""
    name = card["name"]
    worker(worker_id, f"Opening Maps profile: {name}", DIM)
    await asyncio.sleep(random.uniform(*PROFILE_PAUSE))
    await goto_maps(profile, card["url"])
    try:
        await profile.wait_for_selector("h1")
    except PlaywrightTimeout:
        worker(worker_id, f"Maps profile did not load for {name}, skipping.", DIM)
        return None
    try:
        # phone, address and website render together, so once the phone row is there the rest is too
        await profile.wait_for_selector(PHONE_ROW, timeout=PHONE_ROW_TIMEOUT_MS)
    except PlaywrightTimeout:
        worker(worker_id, f"No phone number on Maps profile for {name}, skipping.", DIM)
        return None
    return await profile.evaluate(READ_PROFILE)


def _rating(text: str) -> float:
    """'4.9' -> 4.9, and 0.0 for a business nobody has rated."""
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return 0.0


def _review_count(label: str) -> int:
    """'1,204 reviews' -> 1204"""
    digits = re.sub(r"\D", "", label)
    return int(digits) if digits else 0
