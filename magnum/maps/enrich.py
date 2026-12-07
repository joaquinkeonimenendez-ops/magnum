"""Read what a Maps profile shows the public: hours, description, categories, reviews and photos."""

from __future__ import annotations

import hashlib

import httpx
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeout

from magnum import paths
from magnum.maps.browser import goto_maps, new_context, open_browser
from magnum.models import Lead, Review

MAX_REVIEWS = 3
MAX_PHOTOS = 6
PHOTO_WIDTH = 1200
MIN_REVIEW_STARS = 4
# reviews this long read well on a testimonial card, so they go first
CARD_REVIEW_CHARS = range(60, 401)
SETTLE_TIMEOUT_MS = 4_000

WEEK = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
HOURS_ROW = "tr.y0skZc"
REVIEWS_TAB = 'button[role="tab"]:has-text("Reviews")'
REVIEW = "div.jftiEf"
REVIEW_MORE = "div.jftiEf button.w8nwRe"

READ_OVERVIEW = """
hoursRow => {
    const text = selector => document.querySelector(selector)?.innerText.trim() ?? '';
    const photos = [...document.querySelectorAll('button[aria-label^="Photo of"] img, button.K4UgGe img')]
        .map(img => img.src)
        // /a/ and /a-/ are reviewer avatars
        .filter(src => /^https:\\/\\/lh3\\.googleusercontent\\.com\\/(?!a-?\\/)/.test(src));
    return {
        description: text('[data-item-id="merchant-description"]') || text('.PYvSYb'),
        category: text('button[jsaction*="category"]'),
        hours: [...document.querySelectorAll(hoursRow)].map(row => {
            const cells = row.querySelectorAll('td');
            return [cells[0]?.innerText ?? '', cells[1]?.getAttribute('aria-label') || cells[1]?.innerText || ''];
        }),
        photos,
    };
}
"""

READ_REVIEWS = """
selector => [...document.querySelectorAll(selector)].map(review => ({
    name: review.querySelector('.d4r55')?.innerText.trim() ?? '',
    stars: review.querySelector('span[role="img"][aria-label*="star"]')?.getAttribute('aria-label') ?? '',
    text: review.querySelector('span.wiI7pd')?.innerText.trim() ?? '',
}))
"""


async def enrich(lead: Lead, *, headless: bool = True) -> Lead:
    """Fill the lead from its Maps profile. Missing fields stay empty; only MapsError gets out."""
    lead.enriched = True
    if not lead.maps_url:
        return lead

    async with open_browser(headless) as browser:
        try:
            context = await new_context(browser)
            page = await context.new_page()
            await goto_maps(page, lead.maps_url)
            await page.wait_for_selector("h1")
            overview = await _read_overview(page)
        except PlaywrightError:
            # the profile is gone or Maps changed its markup: the site still builds without this
            return lead
        reviews = await _read_reviews(page)

    lead.description = overview["description"]
    lead.categories = [overview["category"]] if overview["category"] else []
    lead.hours = _week(overview["hours"])
    lead.reviews = _pick_reviews(reviews)
    lead.photos = await _download_photos(overview["photos"], lead.id)
    return lead


async def _read_overview(page: Page) -> dict:
    try:
        # hours sit low in the panel, so once they are in the photos above them are too
        await page.wait_for_selector(HOURS_ROW, state="attached", timeout=SETTLE_TIMEOUT_MS)
    except PlaywrightTimeout:
        pass  # plenty of businesses list no hours
    return await page.evaluate(READ_OVERVIEW, HOURS_ROW)


async def _read_reviews(page: Page) -> list[dict]:
    try:
        # the overview shows a few reviews of its own, and they linger while the tab loads
        preview = await page.query_selector(REVIEW)
        await page.click(REVIEWS_TAB, timeout=SETTLE_TIMEOUT_MS)
        if preview:
            await preview.wait_for_element_state("hidden", timeout=SETTLE_TIMEOUT_MS)
        await page.wait_for_selector(REVIEW, timeout=SETTLE_TIMEOUT_MS)
        await _expand_long_reviews(page)
        return await page.evaluate(READ_REVIEWS, REVIEW)
    except PlaywrightError:
        return []  # no reviews yet, or the tab changed: testimonials are optional


async def _expand_long_reviews(page: Page) -> None:
    """Long reviews are cut off behind a "More" button that goes away once clicked."""
    await page.evaluate("selector => document.querySelectorAll(selector).forEach(more => more.click())", REVIEW_MORE)
    await page.wait_for_function(
        "selector => !document.querySelector(selector)", arg=REVIEW_MORE, timeout=SETTLE_TIMEOUT_MS
    )


def _week(rows: list[list[str]]) -> dict[str, str]:
    """Maps lists the week starting today; put it back in Monday to Sunday order."""
    found = {}
    for day, times in rows:
        day = day.strip().split("\n")[0]
        if day in WEEK and times.strip():
            found[day] = _plain_spaces(times)
    return {day: found[day] for day in WEEK if day in found}


def _pick_reviews(raw: list[dict]) -> list[Review]:
    reviews = []
    for item in raw:
        stars = int(item["stars"][:1]) if item["stars"][:1].isdigit() else 0
        if stars >= MIN_REVIEW_STARS and item["name"] and item["text"]:
            reviews.append(Review(name=item["name"], rating=stars, text=_plain_spaces(item["text"])))
    reviews.sort(key=lambda review: (len(review.text) not in CARD_REVIEW_CHARS, -review.rating))
    return reviews[:MAX_REVIEWS]


def _plain_spaces(text: str) -> str:
    # Maps writes times like "8\u202fAM" with a narrow no-break space
    return text.replace("\u202f", " ").replace("\xa0", " ").strip()


def _full_size(url: str) -> str:
    """Thumbnail urls end in a size like =w224-h298-k-no; ask for a wide version instead."""
    return f"{url.rsplit('=', 1)[0]}=w{PHOTO_WIDTH}"


async def _download_photos(urls: list[str], lead_id: int) -> list[str]:
    wanted = list(dict.fromkeys(_full_size(url) for url in urls))
    if not wanted:
        return []
    folder = paths.PHOTOS / str(lead_id)
    folder.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    seen: set[bytes] = set()
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
        for url in wanted:
            if len(saved) == MAX_PHOTOS:
                break
            try:
                response = await client.get(url)
                response.raise_for_status()
            except httpx.HTTPError:
                continue  # one broken photo should not cost the lead the others
            if not response.headers.get("content-type", "").startswith("image/"):
                continue
            # the cover photo usually shows up again as the first gallery photo, under another url
            digest = hashlib.sha256(response.content).digest()
            if digest in seen:
                continue
            seen.add(digest)
            name = f"{len(saved) + 1}.jpg"
            (folder / name).write_bytes(response.content)
            saved.append(f"{lead_id}/{name}")
    return saved
