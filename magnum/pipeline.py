"""The six phases as plain functions over a Session, plus the run-everything demo."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable

from magnum import paths
from magnum.models import DISQUALIFIED, FOLLOW_UP, NEW, QUALIFIED, SOLD
from magnum.session import Session
from magnum.ui import console as ui


@dataclass
class Phase:
    key: str
    title: str
    blurb: str
    run: Callable[..., object]


def scrape(session: Session, *, sample: bool, cities: list[str] | None = None, limit: int = 20,
           workers: int = 3, headless: bool = True) -> None:
    from magnum.phases import scrape as phase

    asyncio.run(
        phase.run(session.store, session.config, cities=cities, limit=limit, workers=workers,
                  sample=sample, headless=headless)
    )


def qualify(session: Session) -> None:
    from magnum.phases import qualify as phase

    asyncio.run(phase.run(session.store, session.config, session.llm))


def research(session: Session) -> None:
    from magnum.phases import research as phase

    asyncio.run(phase.run(session.config, session.llm))


def generate(session: Session, *, count: int = 1) -> None:
    from magnum.phases import generate as phase

    asyncio.run(phase.run(session.store, session.config, session.llm, count=count))


def deploy(session: Session, *, limit: int = 10, headless: bool = True) -> None:
    from magnum.phases import deploy as phase

    session.hosting.start()
    asyncio.run(phase.run(session.store, session.config, session.hosting, limit=limit, headless=headless))


def sell(session: Session) -> None:
    from magnum.phases import sell as phase

    session.hosting.start()
    phase.run(session.store, session.config, session.hosting, session.llm)


PHASES = [
    Phase("scrape", "Lead generation", "Scrapers find businesses on Google Maps that have no website.", scrape),
    Phase("qualify", "Lead qualification", "Claude agents review each business and decide if a website would help it.", qualify),
    Phase("research", "Web design research", "Claude reads real sites in the industry and writes a design brief.", research),
    Phase("generate", "Template generation", "Claude turns the brief into a new site template.", generate),
    Phase("deploy", "Build and deploy", "Each lead gets a site with its real photos, hours, reviews and contact info.", deploy),
    Phase("sell", "Sell", "A human calls the business with the demo open and a payment link ready.", sell),
]


def status(session: Session) -> dict[str, str]:
    """One short progress note per phase, for the menu."""
    store, kind = session.store, session.config.business_type
    counts = store.counts(kind)
    total = sum(counts.values())
    leads = store.leads(kind)
    built = sum(1 for lead in leads if lead.slug)
    designs = store.templates(kind)
    brief = paths.RESEARCH / f"{kind}.md"
    reviewed = total - counts.get(NEW, 0)
    return {
        "scrape": f"{total} leads" if total else "no leads yet",
        "qualify": f"{counts.get(QUALIFIED, 0) + counts.get(FOLLOW_UP, 0)} qualified, {counts.get(DISQUALIFIED, 0)} turned down"
        if reviewed
        else "not run",
        "research": "brief saved" if brief.exists() else "not run",
        "generate": f"{len(designs)} designs ready",
        "deploy": f"{built} sites built" if built else "nothing built",
        "sell": f"{counts.get(SOLD, 0)} sold",
    }


def run_all(session: Session, *, live: bool = False, limit: int = 12) -> None:
    """Phases 1 to 5 back to back. Selling needs a person, so that one is left to the caller."""
    for number, phase in enumerate(PHASES[:5], start=1):
        ui.say()
        ui.rule()
        ui.say(f"Phase {number}/6: {phase.title}", style=f"bold {ui.LABEL}")
        ui.say(phase.blurb, style=ui.DIM)
        ui.rule()
        if phase.key == "scrape":
            scrape(session, sample=not live, limit=limit)
        elif phase.key == "deploy":
            deploy(session, limit=limit)
        else:
            phase.run(session)
