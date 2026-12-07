"""Phase 1: find businesses with no website, from Google Maps or from the bundled sample."""

from __future__ import annotations

import asyncio
import json
import random

from magnum import paths
from magnum.config import Config
from magnum.maps.browser import MapsError
from magnum.maps.search import find_leads
from magnum.models import Lead, Review
from magnum.store import Store
from magnum.ui.console import DIM, FOUND, SAVED, fail, say, worker

# mid-size US cities: plenty of small trades, fewer agency-built sites than the big metros
DEFAULT_CITIES = ["Sacramento, CA", "Tucson, AZ", "Tulsa, OK", "Knoxville, TN"]

SAMPLE_FILE = paths.SAMPLE / "leads.json"
# seconds between sample leads, only so the log scrolls at a readable speed
SAMPLE_PAUSE = (0.05, 0.25)


async def run(
    store: Store,
    config: Config,
    *,
    cities: list[str] | None = None,
    limit: int = 20,
    workers: int = 3,
    sample: bool = False,
    headless: bool = True,
) -> int:
    """Save up to `limit` new leads and return how many were saved."""
    if sample:
        return await _replay_sample(store, limit, workers)

    cities = cities or DEFAULT_CITIES
    workers = max(1, min(workers, len(cities)))
    saved = 0

    def save(lead: Lead) -> bool:
        nonlocal saved
        if store.add_lead(lead) is None:
            return False
        saved += 1
        return True

    say(f"Starting scrape | workers={workers} | cities={len(cities)} | target={limit} leads")
    try:
        await find_leads(
            config.business_type, cities, workers=workers, limit=limit, headless=headless, on_lead=save
        )
    except MapsError as error:
        fail(str(error))
    say(f"Scrape complete. {saved} new leads.")
    return saved


def load_sample_leads() -> list[Lead]:
    leads = []
    for entry in json.loads(SAMPLE_FILE.read_text(encoding="utf-8")):
        entry["reviews"] = [Review(**review) for review in entry["reviews"]]
        leads.append(Lead(**entry))
    return leads


async def _replay_sample(store: Store, limit: int, workers: int) -> int:
    by_city: dict[str, list[Lead]] = {}
    for lead in load_sample_leads():
        by_city.setdefault(lead.city, []).append(lead)
    cities: asyncio.Queue[str] = asyncio.Queue()
    for city in by_city:
        cities.put_nowait(city)
    workers = max(1, min(workers, len(by_city)))
    saved = 0

    async def replay(worker_id: int) -> None:
        nonlocal saved
        while saved < limit and not cities.empty():
            city = cities.get_nowait()
            worker(worker_id, f"Reading bundled sample results for {by_city[city][0].business_type} in {city}...")
            for lead in by_city[city]:
                await asyncio.sleep(random.uniform(*SAMPLE_PAUSE))
                if saved >= limit:
                    return
                worker(worker_id, f"Parsing sample result card: {lead.name}")
                worker(worker_id, f"Website field is empty on sample profile for {lead.name}", DIM)
                worker(worker_id, f">>> LEAD FOUND <<< {lead.name} | {lead.phone} | NO WEBSITE (SAMPLE DATA)", FOUND)
                if store.add_lead(lead) is None:
                    worker(worker_id, f"{lead.name} is already saved, skipping.", DIM)
                    continue
                saved += 1
                worker(worker_id, "Lead saved to export queue.", SAVED)

    say("Sample mode: replaying bundled fictional businesses. Google Maps is not contacted.")
    say(f"Starting scrape | workers={workers} | cities={len(by_city)} | target={limit} leads")
    await asyncio.gather(*(replay(n) for n in range(1, workers + 1)))
    say(f"Scrape complete. {saved} new leads.")
    return saved
