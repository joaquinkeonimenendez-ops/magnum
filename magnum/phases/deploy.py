"""Phase 5: build a site for each qualified lead and host it."""

from __future__ import annotations

import asyncio

from magnum.config import Config
from magnum.models import QUALIFIED, Lead, Template
from magnum.sites.hosting import Hosting, HostingError
from magnum.sites.render import build_index, build_site, unique_slug
from magnum.store import Store
from magnum.ui import console as ui

HOST_MESSAGES = {
    "local": "serving on this computer",
    "tunnel": "public tunnel up",
    "cloudflare": "deployed to Cloudflare Pages",
}


def _found(lead: Lead) -> str:
    """hours, 5 photos, 3 reviews"""
    parts = []
    if lead.hours:
        parts.append("hours")
    if lead.photos:
        parts.append(f"{len(lead.photos)} photo{'' if len(lead.photos) == 1 else 's'}")
    if lead.reviews:
        parts.append(f"{len(lead.reviews)} review{'' if len(lead.reviews) == 1 else 's'}")
    return ", ".join(parts) or "nothing extra on the Maps profile"


async def _enrich(store: Store, lead: Lead, headless: bool) -> None:
    if lead.enriched or not lead.maps_url:
        return
    from magnum.maps.enrich import enrich  # pulls in Playwright, only needed for scraped leads

    try:
        await enrich(lead, headless=headless)
    except Exception as error:  # scraping fails in many ways and the site can still be built from what we have
        ui.warn(f"Could not read the Maps profile of {lead.name} ({type(error).__name__}), building from what is known.")
        return
    store.update_lead(
        lead.id,
        enriched=lead.enriched,
        description=lead.description,
        categories=lead.categories,
        hours=lead.hours,
        reviews=lead.reviews,
        photos=lead.photos,
    )
    ui.stage("ENRICH", f"{lead.name}: {_found(lead)}")


def _build(store: Store, lead: Lead, template: Template) -> None:
    lead.slug = unique_slug(store, lead)
    lead.template = template.name
    build_site(lead, template)
    store.update_lead(lead.id, slug=lead.slug, template=lead.template)
    ui.stage("BUILD", f"{lead.slug}  (template: {template.name})")


async def _publish(hosting: Hosting, mode: str) -> None:
    try:
        with ui.Heartbeat("HOST", "Putting the sites online"):
            base = await asyncio.to_thread(hosting.publish)
    except HostingError as error:
        hosting.start()
        ui.warn(f"{error}\nThe sites are still served locally at {hosting.local_url}")
        return
    ui.stage("HOST", f"{HOST_MESSAGES.get(mode, mode)}: {base}")


async def run(store: Store, config: Config, hosting: Hosting, *, limit: int = 10, headless: bool = True) -> int:
    templates = store.templates(config.business_type)
    if not templates:
        ui.warn(f"No {config.business_type} template is ready, so no sites were built.")
        return 0
    waiting = [lead for lead in store.leads(config.business_type, [QUALIFIED]) if not lead.slug][:limit]
    if not waiting:
        ui.say("No qualified leads are waiting for a site.")
        return 0

    for lead in waiting:
        await _enrich(store, lead, headless)
        _build(store, lead, templates[0])

    with_site = [lead for lead in store.leads(config.business_type) if lead.slug]
    build_index(with_site)
    await _publish(hosting, config.hosting)

    # the base URL can change between runs (a new tunnel), so refresh every site's link
    for lead in with_site:
        store.update_lead(lead.id, live_url=hosting.url_for(lead))
    for lead in waiting:
        ui.stage("LIVE", hosting.url_for(lead))
    ui.say(f"Deployed {len(waiting)} site{'' if len(waiting) == 1 else 's'}.")
    return len(waiting)
