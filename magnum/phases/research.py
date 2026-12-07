"""Phase 3: Claude looks at real sites in the industry and writes a design brief.

The brief is the input to template generation, so it has to be concrete.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from magnum import paths
from magnum.config import Config
from magnum.llm import strip_code_fence
from magnum.llm.base import LLM, LLMError
from magnum.ui.console import Heartbeat, banner, clock, field, say, stage, warn

BUNDLED_TYPE = "plumber"

SYSTEM = """\
You are a web design researcher. You study real small-business websites and write
design briefs that another designer can build from without seeing the sites.
Report only what you actually saw on pages you opened. Never invent a site, a URL
or a statistic."""

PROMPT = """\
Research what the best {business_type} websites look like, then write a design brief.

How to research:
- Search for real {business_type} business websites that are well designed and
  clearly built to win customers, and open at least five of them. Local, owner-run
  businesses matter more than national chains.
- Read two or three recent articles on what makes a {business_type} or home-service
  website convert visitors into calls.
- Look at structure, copy and visual style, not at the technology.

The brief is used to build a single-page website template that gets filled in with a
real local {business_type}'s name, city, phone, Google rating, reviews, opening hours
and photos. The template must not invent facts (years in business, licenses, awards),
so recommend only patterns that work with that data.

Write the brief in Markdown with exactly these sections:

# {title} website design brief

## Sites reviewed
Three to five real sites you opened: name, URL, and one line on what it does well.

## What visitors need
Who lands on the page, in what situation, and the first three things they look for.

## Section order
The recommended sections from top to bottom, one line each on what goes in it.

## Headlines and calls to action
Patterns that work, with five example headlines and five button labels. Use
{{business_name}}, {{city}} and {{phone}} as placeholders.

## Trust signals
What builds trust using only the data listed above, and where each one goes.

## Visual directions
Three clearly different directions. For each: a two-word name, the mood, a palette
as hex codes (primary, secondary, accent, background, text), a Google Fonts pairing
(headings and body), and the hero layout.

## Things to avoid
Specific mistakes seen on weak sites in this industry.

Return only the brief, starting with the "# " title line. Keep it under 900 words."""


async def run(config: Config, llm: LLM | None) -> Path:
    business_type = config.business_type
    banner("TEMPLATE RESEARCH")
    say()
    field("Business type", business_type)
    paths.ensure_dirs()
    target = paths.RESEARCH / f"{business_type}.md"

    if llm is None:
        return _use_bundled_brief(business_type, target)

    field("Research model", f"{llm.model_label('smart')} ({llm.name})")
    stage("BOOT", "Starting research agent")
    stage("CONFIG", f"business_type={business_type}")

    searches = 0
    pages = 0
    with Heartbeat("RESEARCH", f"Researching existing {business_type} websites") as beat:

        def on_progress(status: str) -> None:
            nonlocal searches, pages
            if status.startswith("searching:"):
                searches += 1
            elif status.startswith("reading:"):
                pages += 1
            beat.update(status)

        answer = await llm.complete(
            PROMPT.format(business_type=business_type, title=business_type.capitalize()),
            system=SYSTEM,
            tier="smart",
            web_search=True,
            max_tokens=16000,
            on_progress=on_progress,
        )
        elapsed = beat.elapsed

    brief = strip_code_fence(answer)
    if not brief:
        raise LLMError("Claude returned an empty brief.")
    target.write_text(brief + "\n", encoding="utf-8")
    stage("RESEARCH", f"ran {searches} searches, read {pages} pages in {clock(elapsed)}")
    stage("BRIEF", f"saved {target.relative_to(paths.DATA.parent).as_posix()}")
    return target


def bundled_brief(business_type: str) -> Path:
    return paths.SAMPLE / f"research_{business_type}.md"


def _use_bundled_brief(business_type: str, target: Path) -> Path:
    source = bundled_brief(business_type)
    if not source.exists():
        source = bundled_brief(BUNDLED_TYPE)
        warn(f"No AI connected and no bundled brief for {business_type}, using the {BUNDLED_TYPE} one.")
    else:
        say("No AI connected: using the brief bundled with Magnum, not a fresh web search.")
    shutil.copyfile(source, target)
    stage("BRIEF", f"saved {target.relative_to(paths.DATA.parent).as_posix()}")
    return target

