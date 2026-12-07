"""Phase 2: score every new lead and keep the ones worth a sales call.

One small model call per lead, several at a time, shown on a live dashboard.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

from rich.console import Group
from rich.live import Live
from rich.text import Text

from magnum.config import Config
from magnum.llm.base import LLM, LLMError
from magnum.models import DISQUALIFIED, NEW, QUALIFIED, Lead
from magnum.store import Store
from magnum.ui.console import DIM, LABEL, console, say, warn

PASS_SCORE = 75
RECENT_DECISIONS = 14
REASON_LENGTH = 70
FAILED = "failed"

SYSTEM = f"""\
You qualify sales leads for a small agency whose offer is: "we build and host a
website for your business for a small setup fee and a low monthly price".

Every lead is a local business found on Google Maps with a phone number and no
website. Score how good a prospect it is from 0 to 100.

The ideal customer is an established, well reviewed local business:
- many Google reviews (dozens or more) with a rating of about 4.3 or higher:
  real customers, real revenue, and a reputation a website can show off
- clearly a real operating business (specific name, services, hours, a phone)
- an owner-operated trade or shop, not a franchise branch or a national chain,
  which would already have a corporate site

Weak prospects: very few reviews, a poor rating, signs the business is closed,
a duplicate or placeholder listing, or a chain location.

A score of {PASS_SCORE} or more means "worth a sales call". Use the whole range.

Answer with one JSON object and nothing else:
{{"score": <integer 0-100>, "reason": "<one short line, under 12 words, the deciding factor>"}}"""


@dataclass
class Decision:
    time: str
    lead: Lead
    outcome: str  # QUALIFIED, DISQUALIFIED or FAILED
    score: int | None
    reason: str


@dataclass
class Board:
    """Everything the dashboard shows. Workers change it, Live redraws it."""

    title: str
    total: int
    active: int = 0
    qualified: int = 0
    disqualified: int = 0
    failed: int = 0
    recent: deque[Decision] = field(default_factory=lambda: deque(maxlen=RECENT_DECISIONS))

    @property
    def processed(self) -> int:
        return self.qualified + self.disqualified + self.failed

    def record(self, lead: Lead, outcome: str, score: int | None, reason: str) -> None:
        if outcome == QUALIFIED:
            self.qualified += 1
        elif outcome == DISQUALIFIED:
            self.disqualified += 1
        else:
            self.failed += 1
        now = datetime.now().strftime("%H:%M:%S")
        self.recent.append(Decision(now, lead, outcome, score, reason))

    def render(self) -> Group:
        # one char short of the terminal so a full row never wraps and scrolls the screen
        width = min(console.width - 1, 110)
        queue = self.total - self.processed - self.active
        scored = self.qualified + self.disqualified
        rate = 100 * self.qualified / scored if scored else 0.0

        counts = Text("Qualified: ")
        counts.append(str(self.qualified), style="bright_green")
        counts.append(" | Disqualified: ")
        counts.append(str(self.disqualified), style="bright_red")
        counts.append(f" | Success Rate: {rate:5.1f}%")
        if self.failed:
            counts.append(" | Failed: ")
            counts.append(str(self.failed), style="yellow")

        lines = [
            Text("=" * width),
            Text(self.title, style=f"bold {LABEL}"),
            Text(f"Active Agentic Processes: {self.active} | Queue Depth: {queue} | Processed: {self.processed}/{self.total}"),
            counts,
            Text("=" * width),
            Text("Recent Decisions", style="bold"),
            Text("-" * width, style=DIM),
            *(_decision_line(decision) for decision in self._visible()),
            Text("-" * width, style=DIM),
        ]
        for line in lines:
            line.truncate(width, overflow="ellipsis")
            line.no_wrap = True
        return Group(*lines)

    def _visible(self) -> list[Decision]:
        # on a short terminal show fewer rows instead of letting the dashboard scroll
        rows = max(3, min(RECENT_DECISIONS, console.height - 9))
        return list(self.recent)[-rows:]


def _decision_line(decision: Decision) -> Text:
    style = {QUALIFIED: "", DISQUALIFIED: "bright_red", FAILED: "yellow"}[decision.outcome]
    score = "--" if decision.score is None else str(decision.score)
    lead = decision.lead
    return Text(
        f"[{decision.time}] {decision.outcome.upper():<12} score={score:<3}| "
        f"{lead.name} ({lead.city}) | {decision.reason}",
        style=style,
    )


async def run(store: Store, config: Config, llm: LLM | None, *, concurrency: int = 10) -> tuple[int, int]:
    leads = store.leads(config.business_type, [NEW])
    if not leads:
        say("No new leads to qualify.")
        return 0, 0

    board = Board(title=_title(llm), total=len(leads))
    slots = asyncio.Semaphore(max(1, concurrency))
    errors: list[str] = []

    async def qualify(lead: Lead) -> None:
        async with slots:
            board.active += 1
            try:
                score, reason = await score_lead(lead, llm)
            except (LLMError, ValueError) as error:
                # one bad answer must not stop the run, the lead stays NEW for the next one
                errors.append(str(error))
                board.record(lead, FAILED, None, shorten(str(error)))
            else:
                status = QUALIFIED if score >= PASS_SCORE else DISQUALIFIED
                store.update_lead(lead.id, score=score, reason=reason, status=status)
                board.record(lead, status, score, reason)
            finally:
                board.active -= 1

    with Live(get_renderable=board.render, console=console, refresh_per_second=8):
        await asyncio.gather(*(qualify(lead) for lead in leads))

    if errors:
        warn(f"{len(errors)} leads could not be scored and stay new. First error: {errors[0]}")
    return board.qualified, board.disqualified


def _title(llm: LLM | None) -> str:
    if llm is None:
        return "Qualifying Leads with built-in rules (no AI connected)"
    family = llm.model_label("fast").split()[0].upper()
    return f"Qualifying Leads with {family} Agents"


async def score_lead(lead: Lead, llm: LLM | None) -> tuple[int, str]:
    if llm is None:
        return rule_score(lead)
    answer = await llm.complete(lead_prompt(lead), system=SYSTEM, tier="fast")
    return parse_answer(answer)


def rule_score(lead: Lead) -> tuple[int, str]:
    """The no-AI scorer: enough reviews to trust, then better rating and more reviews score higher."""
    if not lead.phone:
        return 0, "no phone number"
    if lead.review_count < 5:
        return 40, "too few reviews to trust"
    if lead.rating < 4.0:
        return 55, f"rating {lead.rating:.1f} is weak"
    rating_points = round((lead.rating - 4.0) * 20)  # up to 20 for a 5.0
    review_points = min(20, lead.review_count // 5)  # 20 at 100 reviews
    return 60 + rating_points + review_points, f"{lead.rating:.1f} stars from {lead.review_count} reviews, no site"


def lead_prompt(lead: Lead) -> str:
    facts = {
        "name": lead.name,
        "business_type": lead.business_type,
        "city": lead.city,
        "phone": lead.phone,
        "google_rating": lead.rating,
        "google_review_count": lead.review_count,
        "website": None,
    }
    if lead.categories:
        facts["categories"] = lead.categories
    if lead.description:
        facts["description"] = lead.description
    if lead.hours:
        facts["hours"] = lead.hours
    if lead.reviews:
        facts["sample_reviews"] = [f"{review.rating}/5: {review.text[:200]}" for review in lead.reviews[:3]]
    return "Score this lead.\n\n" + json.dumps(facts, indent=2, ensure_ascii=False)


def parse_answer(answer: str) -> tuple[int, str]:
    """Pull {score, reason} out of the model's answer, tolerating fences or stray prose around it."""
    found = re.search(r"\{.*\}", answer, re.DOTALL)
    if not found:
        raise ValueError(f"no JSON in the answer: {answer[:60]!r}")
    try:
        data = json.loads(found.group())
        score = round(float(data["score"]))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"unreadable answer: {answer[:60]!r}") from error
    return max(0, min(100, score)), shorten(str(data.get("reason") or "no reason given"))


def shorten(text: str, length: int = REASON_LENGTH) -> str:
    text = " ".join(text.split())
    if len(text) <= length:
        return text
    return text[: length - 3].rstrip() + "..."
