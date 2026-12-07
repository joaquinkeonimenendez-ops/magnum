"""Turns a lead and a Jinja template into a static site folder, and checks templates before use."""

from __future__ import annotations

import re
import shutil
from html import escape
from pathlib import Path

from jinja2 import TemplateSyntaxError, meta
from jinja2.sandbox import SandboxedEnvironment

from magnum import paths
from magnum.models import Lead, Review, Template, slugify
from magnum.sites.contract import CONTACT_FIELDS, CONTACT_FORM_ID, REQUIRED_SECTION_IDS, REQUIRED_VARIABLES
from magnum.store import Store

OPTIONAL_VARIABLES = (
    "phone_digits",
    "address",
    "rating",
    "review_count",
    "maps_url",
    "description",
    "categories",
    "hours",
    "is_24_7",
    "photos",
    "reviews",
)

# a made-up business that fills every variable, used to try templates out
PREVIEW = Lead(
    business_type="plumber",
    name="Riverbend Plumbing Co",
    city="Sacramento, CA",
    phone="(916) 555-0142",
    address="412 Alder St",
    rating=4.8,
    review_count=127,
    maps_url="https://maps.google.com/?q=Riverbend+Plumbing+Co",
    description="Neighborhood plumbing shop for repairs, drain cleaning and water heaters.",
    categories=["Plumber", "Drain cleaning", "Water heater repair"],
    hours={
        "Monday": "7 AM to 6 PM",
        "Tuesday": "7 AM to 6 PM",
        "Wednesday": "7 AM to 6 PM",
        "Thursday": "7 AM to 6 PM",
        "Friday": "7 AM to 6 PM",
        "Saturday": "8 AM to 2 PM",
        "Sunday": "Closed",
    },
    reviews=[
        Review("Dana R.", 5, "Showed up on time and fixed the leak under our sink in under an hour."),
        Review("Marcus T.", 5, "Replaced our water heater the same day we called. Clean work, fair price."),
        Review("Priya S.", 4, "Clear quote up front and they kept us posted the whole time."),
    ],
    slug="riverbend-plumbing-co-sacramento-ca",
)
PREVIEW_PHOTOS = [f"photos/{n}.jpg" for n in range(1, 5)]
BARE = Lead(business_type="plumber", name="Riverbend Plumbing Co", city="Sacramento, CA", phone="(916) 555-0142")

ALWAYS_OPEN_CLAIM = re.compile(r"24\s*/\s*7|24[\s-]*hours?\b|24[\s-]*hrs?\b|a?round[\s-]the[\s-]clock", re.IGNORECASE)
REVIEW_LIMIT = 320  # google reviews can run to a full page
HANDLER_FILE = Path(__file__).with_name("contact_form.js")
HANDLER_BLOCK = re.compile(r'\s*<script id="magnum-contact".*?</script>', re.DOTALL)

# templates can be written by a model and reviews come from the web: sandbox the first, escape the second
_env = SandboxedEnvironment(autoescape=True)


def _is_24_7(hours: dict[str, str]) -> bool:
    return bool(hours) and all("24 hours" in text.lower() for text in hours.values())


def _excerpt(text: str, limit: int = REVIEW_LIMIT) -> str:
    """Cut a long review at the last full sentence that fits, so cards stay about the same height."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if end > limit // 3:
        return cut[: end + 1]
    return cut.rsplit(" ", 1)[0] + "..."


def _context(lead: Lead, photos: list[str]) -> dict[str, object]:
    return {
        "business_name": lead.name,
        "city": lead.city,
        "phone": lead.phone,
        "phone_digits": lead.phone_digits,
        "address": lead.address,
        "rating": lead.rating,
        "review_count": lead.review_count,
        "maps_url": lead.maps_url,
        "description": lead.description,
        "categories": lead.categories,
        "hours": lead.hours,
        "is_24_7": _is_24_7(lead.hours),
        "photos": photos,
        "reviews": [Review(r.name, r.rating, _excerpt(r.text)) for r in lead.reviews],
    }


def _form_problems(source: str) -> list[str]:
    form = re.search(rf'<form\b[^>]*\bid=["\']{CONTACT_FORM_ID}["\'].*?</form>', source, re.DOTALL | re.IGNORECASE)
    if not form:
        return [f'missing contact form: <form id="{CONTACT_FORM_ID}">']
    problems = [
        f'contact form has no field named "{name}"'
        for name in CONTACT_FIELDS
        if not re.search(rf'\bname=["\']{name}["\']', form.group())
    ]
    if not re.search(r'\bid=["\']formStatus["\']', source):
        problems.append('missing <div id="formStatus"></div> for the form result text')
    return problems


def _render_problems(source: str) -> list[str]:
    problems = []
    cases = (("a full lead", PREVIEW, PREVIEW_PHOTOS), ("a lead with no optional data", BARE, []))
    for label, lead, photos in cases:
        try:
            page = _env.from_string(source).render(_context(lead, photos))
        except Exception as error:  # template code is untrusted, whatever it raises is a finding
            problems.append(f"fails to render with {label}: {type(error).__name__}: {error}")
            continue
        if "{{" in page or "{%" in page:
            problems.append(f"template syntax is visible in the page rendered with {label}")
        claim = ALWAYS_OPEN_CLAIM.search(page)
        if claim:
            problems.append(f'claims "{claim.group()}" outside {{% if is_24_7 %}}')
    return problems


def validate_template(html: str) -> list[str]:
    """Human-readable problems with a template, [] when it is good to use."""
    try:
        tree = _env.parse(html)
    except TemplateSyntaxError as error:
        return [f"Jinja syntax error on line {error.lineno}: {error.message}"]

    used = meta.find_undeclared_variables(tree) - set(_env.globals)
    problems = [f"required variable {{{{ {name} }}}} is not used" for name in REQUIRED_VARIABLES if name not in used]
    unknown = sorted(used - set(REQUIRED_VARIABLES) - set(OPTIONAL_VARIABLES))
    problems += [f"unknown variable {{{{ {name} }}}}, it will always be empty" for name in unknown]
    problems += [
        f'missing section id="{section}"'
        for section in REQUIRED_SECTION_IDS
        if not re.search(rf'\bid=["\']{section}["\']', html)
    ]
    return problems + _form_problems(html) + _render_problems(html)


def unique_slug(store: Store, lead: Lead) -> str:
    """slugify(name, city), with -2, -3... when another lead already has that folder."""
    base = slugify(lead.name, lead.city) or f"site-{lead.id}"
    slug, n = base, 1
    while True:
        owner = store.lead_by_slug(slug)
        if owner is None or owner.id == lead.id:
            return slug
        n += 1
        slug = f"{base}-{n}"


def _site_folder(lead: Lead) -> Path:
    return paths.SITES / (lead.slug or slugify(lead.name, lead.city))


def _copy_photos(lead: Lead, folder: Path) -> list[str]:
    """Copy the lead's photos next to the page so the folder works on any static host."""
    urls = []
    for source in (paths.PHOTOS / photo for photo in lead.photos):
        if not source.is_file():
            continue
        target = folder / "photos" / f"{len(urls) + 1}{source.suffix.lower() or '.jpg'}"
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(source, target)
        urls.append(f"photos/{target.name}")
    return urls


def _with_handler(page: str, lead: Lead) -> str:
    """Add the contact form script, replacing an older copy if the page already has one."""
    slug = lead.slug or slugify(lead.name, lead.city)
    script = (
        f'\n<script id="magnum-contact" data-slug="{escape(slug)}" data-phone="{escape(lead.phone)}">\n'
        f"{HANDLER_FILE.read_text(encoding='utf-8')}</script>\n"
    )
    page = HANDLER_BLOCK.sub("", page)
    end = page.lower().rfind("</body>")
    if end == -1:
        return page + script
    return page[:end].rstrip() + script + page[end:]


def build_site(lead: Lead, template: Template) -> Path:
    """Render the lead's site into paths.SITES/<slug>/ and return that folder."""
    source = (Path(template.path) / "index.html").read_text(encoding="utf-8")
    folder = _site_folder(lead)
    folder.mkdir(parents=True, exist_ok=True)
    page = _env.from_string(source).render(_context(lead, _copy_photos(lead, folder)))
    (folder / "index.html").write_text(_with_handler(page, lead), encoding="utf-8")
    return folder


def read_site(lead: Lead) -> str:
    """The lead's page without the injected script, ready to hand to an editor."""
    page = (_site_folder(lead) / "index.html").read_text(encoding="utf-8")
    return HANDLER_BLOCK.sub("", page)


def edit_site(lead: Lead, html: str) -> None:
    (_site_folder(lead) / "index.html").write_text(_with_handler(html, lead), encoding="utf-8")


INDEX_PAGE = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex">
<title>Demo sites</title>
<style>
  body {{ margin: 0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; background: #f5f6f8; color: #1c2430; }}
  main {{ max-width: 760px; margin: 0 auto; padding: 56px 20px; }}
  h1 {{ font-size: 1.7rem; margin: 0 0 6px; }}
  p {{ color: #5b6675; margin: 0 0 28px; }}
  ul {{ list-style: none; padding: 0; margin: 0; display: grid; gap: 10px; }}
  a {{ display: flex; justify-content: space-between; gap: 16px; padding: 16px 18px; background: #fff;
       border: 1px solid #e2e6ec; border-radius: 10px; color: inherit; text-decoration: none; }}
  a:hover {{ border-color: #2f6fed; }}
  span {{ color: #5b6675; white-space: nowrap; }}
</style>
</head>
<body>
<main>
  <h1>Demo sites</h1>
  <p>{summary}</p>
  <ul>
{items}
  </ul>
</main>
</body>
</html>
"""


def build_index(leads: list[Lead]) -> None:
    """Write paths.SITES/index.html, a plain list of the sites that have been built."""
    built = [lead for lead in leads if lead.slug]
    items = "\n".join(
        f'    <li><a href="{escape(lead.slug)}/"><strong>{escape(lead.name)}</strong>'
        f"<span>{escape(lead.city)}</span></a></li>"
        for lead in built
    )
    summary = f"{len(built)} site{'' if len(built) == 1 else 's'} built by Magnum for businesses that had none."
    paths.SITES.mkdir(parents=True, exist_ok=True)
    (paths.SITES / "index.html").write_text(INDEX_PAGE.format(summary=summary, items=items), encoding="utf-8")
