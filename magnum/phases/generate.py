"""Phase 4: Claude writes a new site template from the design brief.

Each template is one Jinja file. It is validated before it is registered, and
Claude gets one chance to fix whatever the validator found.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote_plus

from magnum import paths
from magnum.config import Config
from magnum.llm import extract_html
from magnum.llm.base import LLM, LLMError
from magnum.models import Template, slugify
from magnum.phases.research import BUNDLED_TYPE, bundled_brief
from magnum.sites.contract import TEMPLATE_CONTRACT
from magnum.store import Store
from magnum.ui.console import Heartbeat, banner, clock, fail, field, say, stage

MAX_TOKENS = 64000
FALLBACK_NAME = "design"
# the model labels its own work on line 2: <!-- name: copperline | style: navy and brass, serif headlines -->
LABEL_COMMENT = re.compile(r"<!--\s*name:\s*([^|>]+?)\s*\|\s*style:\s*(.*?)\s*-->", re.IGNORECASE | re.DOTALL)

SYSTEM = """\
You are a senior web designer who hand-writes production HTML and CSS for local
service businesses. Your pages look like the work of a good agency: a clear visual
idea, confident typography, generous spacing, and copy that sounds like a person.
You return complete files, never fragments or explanations."""

PROMPT = """\
Design a new single-page website template for a local {business_type} business.

## Design brief (from research on real {business_type} sites)

{brief}

## Template contract (every rule is checked by a validator)

{contract}

## Designs that already exist

{existing}

Yours must be visibly different from all of them at a glance: a different palette,
different fonts and a different hero layout. Pick one visual direction from the
brief, or your own if the existing designs already cover them.

## What good looks like

- A complete page: sticky navbar, hero with the phone number as the main call to
  action, services, reasons to choose this business, reviews, gallery, opening
  hours, service area, contact form, footer. Wrap every section that depends on
  optional data in {{% if %}} so the page still looks finished without it.
- Real design work in the CSS: a type scale, consistent spacing, hover and focus
  states, a mobile menu, and a layout that holds from 360px to wide screens.
  Expect 1200 to 2000 lines in total.
- Services and copy are generic to the trade and true for any {business_type}.
  Nothing specific to one business that the variables do not provide.
- Stock photos only from images.unsplash.com URLs you are confident exist, each
  with a CSS background color behind it in case it fails to load.

## Output

Return only the HTML document, no Markdown fences and no commentary.
Line 1 is <!DOCTYPE html>. Line 2 is a comment that names the design:
<!-- name: one-lowercase-word | style: palette, fonts and layout in under 15 words -->
The name is a short evocative word for the look (like "harbor" or "ember"), not
one already used above."""

FIX_PROMPT = """\
This website template failed validation. Fix every problem listed and change
nothing else about the design.

## Problems

{problems}

## Template contract

{contract}

## The template

{html}

Return only the complete corrected HTML document, no Markdown fences and no
commentary, keeping the name comment on line 2."""


def seed_templates(store: Store, business_type: str) -> list[Template]:
    """Register the templates that ship with Magnum. Safe to call on every start."""
    folder = paths.SEED_TEMPLATES / business_type
    if not folder.is_dir():
        return []
    return [
        store.add_template(Template(business_type, design.name, str(design), origin="seed"))
        for design in sorted(folder.iterdir())
        if (design / "index.html").is_file()
    ]


async def run(store: Store, config: Config, llm: LLM | None, *, count: int = 1) -> list[Template]:
    business_type = config.business_type
    banner("TEMPLATE GENERATION")
    say()
    field("Business type", business_type)
    if llm is None:
        say("Generating new designs needs Claude. Connect it in setup; the bundled templates work without it.")
        return []

    field("Design model", f"{llm.model_label('smart')} ({llm.name})")
    brief_file = _brief_file(business_type)
    stage("BOOT", "Starting design agent")
    stage("CONFIG", f"business_type={business_type} count={count} brief={brief_file.name if brief_file else 'none'}")
    brief = brief_file.read_text(encoding="utf-8") if brief_file else "No brief available, use your own judgment."

    created: list[Template] = []
    for number in range(1, count + 1):
        try:
            template = await _generate_one(store, llm, business_type, brief, f"{number} of {count}")
        except LLMError as error:
            # keep going, the other designs in this batch can still succeed
            fail(f"Template {number} of {count} failed: {error}")
            continue
        if template:
            created.append(template)
    return created


async def _generate_one(store: Store, llm: LLM, business_type: str, brief: str, position: str) -> Template | None:
    from magnum.sites.render import validate_template

    prompt = PROMPT.format(
        business_type=business_type,
        brief=brief.strip(),
        contract=TEMPLATE_CONTRACT,
        existing=_existing_designs(store, business_type),
    )
    html, elapsed = await _ask_for_html(llm, prompt, "GENERATE", f"Designing template {position}")
    name = _unique_name(store, business_type, _label(html)[0])
    stage("GENERATE", f"{name}: {len(html.splitlines())} lines in {clock(elapsed)}")

    folder = paths.TEMPLATES / business_type / name
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "index.html"
    target.write_text(html, encoding="utf-8")

    problems = validate_template(html)
    if problems:
        stage("VALIDATE", f"{len(problems)} problems: {'; '.join(problems)[:200]}")
        fix = FIX_PROMPT.format(problems="\n".join(f"- {p}" for p in problems), contract=TEMPLATE_CONTRACT, html=html)
        html, elapsed = await _ask_for_html(llm, fix, "FIX", f"Fixing {name}")
        target.write_text(html, encoding="utf-8")
        problems = validate_template(html)
        stage("FIX", f"rewritten in {clock(elapsed)}, {len(problems)} problems left")
    if problems:
        fail(f"{name} still fails validation and was not registered: {'; '.join(problems)[:300]}")
        return None

    stage("VALIDATE", "template passes every check")
    template = store.add_template(Template(business_type, name, str(folder), origin="ai"))
    stage("SAVED", target.relative_to(paths.DATA.parent).as_posix())
    return template


async def _ask_for_html(llm: LLM, prompt: str, tag: str, message: str) -> tuple[str, float]:
    with Heartbeat(tag, message) as beat:
        answer = await llm.complete(prompt, system=SYSTEM, tier="smart", max_tokens=MAX_TOKENS)
        return extract_html(answer), beat.elapsed


def _label(html: str) -> tuple[str, str]:
    """(name, style) from the comment the model writes on line 2. Empty strings if it left it out."""
    found = LABEL_COMMENT.search(html[:2000])
    if not found:
        return "", ""
    return found.group(1).strip(), " ".join(found.group(2).split())


def _unique_name(store: Store, business_type: str, wanted: str) -> str:
    base = slugify(wanted)[:24].strip("-") or FALLBACK_NAME
    taken = {template.name for template in store.templates(business_type, status=None)}
    for folder in (paths.TEMPLATES / business_type, paths.SEED_TEMPLATES / business_type):
        if folder.is_dir():
            taken.update(child.name for child in folder.iterdir())
    name, number = base, 2
    while name in taken:
        name = f"{base}-{number}"
        number += 1
    return name


def _existing_designs(store: Store, business_type: str) -> str:
    lines = []
    for template in store.templates(business_type, status=None):
        source = Path(template.path) / "index.html"
        style = _describe_style(source.read_text(encoding="utf-8")) if source.is_file() else ""
        lines.append(f"- {template.name}: {style or 'style unknown'}")
    return "\n".join(lines) or "None yet, this is the first design."


def _describe_style(html: str) -> str:
    """What the model said about its own design, or for hand-made templates the colors and fonts in the CSS."""
    style = _label(html)[1]
    if style:
        return style
    colors = [
        f"{role} {found.group(1).strip()}"
        for role in ("primary", "secondary", "accent")
        if (found := re.search(rf"--{role}-color:\s*([^;]+);", html))
    ]
    fonts = [unquote_plus(font) for font in re.findall(r"family=([^:&\"']+)", html)]
    parts = colors + ([f"fonts {', '.join(dict.fromkeys(fonts))}"] if fonts else [])
    return ", ".join(parts)


def _brief_file(business_type: str) -> Path | None:
    for candidate in (paths.RESEARCH / f"{business_type}.md", bundled_brief(business_type), bundled_brief(BUNDLED_TYPE)):
        if candidate.is_file():
            return candidate
    return None
