"""The interactive main menu: the six phases with where each one stands."""

from __future__ import annotations

import questionary

from magnum import pipeline
from magnum.llm.base import LLMError
from magnum.session import Session
from magnum.sites.hosting import HostingError
from magnum.ui import console as ui
from magnum.ui import setup


def run(session: Session) -> None:
    while True:
        ui.say()
        ui.banner("MAGNUM")
        ui.say(setup.summary(session.config), style=ui.DIM)
        choice = questionary.select("What next?", choices=_choices(session)).ask()
        if choice in (None, "quit"):
            return
        try:
            _dispatch(session, choice)
        except KeyboardInterrupt:
            ui.warn("Stopped.")
        except (LLMError, HostingError) as error:
            ui.fail(str(error))


def _choices(session: Session) -> list[questionary.Choice]:
    notes = pipeline.status(session)
    choices = [
        questionary.Choice(f"{number}. {phase.title:<22} {notes[phase.key]}", phase.key)
        for number, phase in enumerate(pipeline.PHASES, start=1)
    ]
    choices += [
        questionary.Separator(),
        questionary.Choice("Run phases 1-5 end to end", "all"),
        questionary.Choice("Settings", "setup"),
        questionary.Choice("Quit", "quit"),
    ]
    return choices


def _dispatch(session: Session, choice: str) -> None:
    if choice == "setup":
        session.reload(setup.run(session.config))
    elif choice == "all":
        live = _ask_source()
        if live is not None:
            pipeline.run_all(session, live=live)
    elif choice == "scrape":
        _scrape(session)
    else:
        next(phase for phase in pipeline.PHASES if phase.key == choice).run(session)


def _ask_source() -> bool | None:
    """True for a live Google Maps scrape, False for sample leads, None if cancelled."""
    return questionary.select(
        "Where should leads come from?",
        choices=[
            questionary.Choice("Bundled sample leads (instant, fictional businesses)", False),
            questionary.Choice("Scrape Google Maps live (downloads a browser the first time)", True),
        ],
    ).ask()


def _scrape(session: Session) -> None:
    from magnum.phases.scrape import DEFAULT_CITIES

    live = _ask_source()
    if live is None:
        return
    if not live:
        pipeline.scrape(session, sample=True)
        return
    answer = questionary.text("Cities to search, separated by ;", default="; ".join(DEFAULT_CITIES[:2])).ask()
    if answer is None:
        return
    cities = [city.strip() for city in answer.split(";") if city.strip()]
    pipeline.scrape(session, sample=False, cities=cities or None)
