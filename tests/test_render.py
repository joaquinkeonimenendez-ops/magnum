from pathlib import Path

import pytest

from magnum import paths
from magnum.models import Lead, Review, Template
from magnum.sites import render

SEEDS = sorted((paths.SEED_TEMPLATES / "plumber").glob("*/index.html"))

MINIMAL = """<html><body>
<section id="hero"><h1>{{ business_name }}</h1><p>{{ city }}</p><a href="tel:{{ phone_digits }}">{{ phone }}</a></section>
<section id="services">{% for photo in photos %}<img src="{{ photo }}">{% endfor %}
{% for review in reviews %}<blockquote>{{ review.text }} {{ review.name }}</blockquote>{% endfor %}</section>
<section id="contact"><form id="contactForm"><input name="name"><input name="email"><input name="phone">
<select name="service"></select><textarea name="message"></textarea></form><div id="formStatus"></div></section>
</body></html>"""


def make_template(folder: Path, source: str = MINIMAL) -> Template:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(source, encoding="utf-8")
    return Template("plumber", folder.name, str(folder))


def make_lead(**changes) -> Lead:
    lead = Lead("plumber", "Ace Plumbing", "Reno, NV", "(775) 555-0101", slug="ace-plumbing-reno-nv", id=1)
    for name, value in changes.items():
        setattr(lead, name, value)
    return lead


def test_three_seed_templates_ship():
    assert len(SEEDS) == 3


@pytest.mark.parametrize("seed", SEEDS, ids=lambda path: path.parent.name)
def test_seed_templates_are_valid(seed):
    assert render.validate_template(seed.read_text(encoding="utf-8")) == []


def test_minimal_template_is_valid():
    assert render.validate_template(MINIMAL) == []


def test_syntax_error_is_reported_with_its_line():
    problems = render.validate_template("<p>ok</p>\n{% if phone %}")
    assert len(problems) == 1
    assert "line 2" in problems[0]


def test_missing_pieces_are_each_reported():
    broken = MINIMAL.replace("{{ city }}", "").replace('id="services"', "").replace('<input name="email">', "")
    problems = "\n".join(render.validate_template(broken))
    assert "{{ city }}" in problems
    assert 'id="services"' in problems
    assert '"email"' in problems


def test_missing_form_and_unknown_variable():
    broken = MINIMAL.replace('id="contactForm"', 'id="quote"').replace("</body>", "{{ owner_name }}</body>")
    problems = "\n".join(render.validate_template(broken))
    assert "contactForm" in problems
    assert "owner_name" in problems


def test_always_open_claim_is_only_allowed_behind_the_flag():
    claim = MINIMAL.replace("</body>", "<p>Open 24/7 for emergencies</p></body>")
    guarded = MINIMAL.replace("</body>", "{% if is_24_7 %}<p>Open 24/7</p>{% endif %}</body>")
    assert any("24/7" in problem for problem in render.validate_template(claim))
    assert render.validate_template(guarded) == []


def test_render_error_is_a_problem_not_a_crash():
    broken = MINIMAL.replace("</body>", "{{ reviews[0].text.upper() }}</body>")
    assert any("fails to render" in problem for problem in render.validate_template(broken))


def test_build_site_writes_page_with_form_handler(home):
    folder = render.build_site(make_lead(), make_template(home / "tpl"))

    assert folder == paths.SITES / "ace-plumbing-reno-nv"
    page = (folder / "index.html").read_text(encoding="utf-8")
    assert "<h1>Ace Plumbing</h1>" in page
    assert 'href="tel:7755550101"' in page
    assert page.count('id="magnum-contact"') == 1
    assert 'data-slug="ace-plumbing-reno-nv"' in page
    assert page.index("magnum-contact") < page.index("</body>")


def test_review_text_is_escaped(home):
    lead = make_lead(reviews=[Review("Sam <b>", 5, "<script>alert(1)</script>")])
    page = (render.build_site(lead, make_template(home / "tpl")) / "index.html").read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page


def test_photos_are_copied_next_to_the_page(home):
    source = paths.PHOTOS / "7"
    source.mkdir(parents=True)
    (source / "1.jpg").write_bytes(b"one")
    (source / "2.JPG").write_bytes(b"two")
    lead = make_lead(photos=["7/1.jpg", "7/2.JPG", "7/missing.jpg"])

    folder = render.build_site(lead, make_template(home / "tpl"))

    assert (folder / "photos" / "1.jpg").read_bytes() == b"one"
    assert (folder / "photos" / "2.jpg").read_bytes() == b"two"
    page = (folder / "index.html").read_text(encoding="utf-8")
    assert '<img src="photos/1.jpg"><img src="photos/2.jpg">' in page
    assert "missing" not in page


def test_always_open_hours_set_the_flag(home):
    source = MINIMAL.replace("</body>", "{% if is_24_7 %}<p>ALWAYS OPEN</p>{% endif %}</body>")
    template = make_template(home / "tpl", source)
    days = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

    always = make_lead(hours={day: "Open 24 hours" for day in days})
    weekdays = make_lead(slug="other", hours={day: "Open 24 hours" for day in days[:5]} | {"Sunday": "Closed"})

    assert "ALWAYS OPEN" in (render.build_site(always, template) / "index.html").read_text(encoding="utf-8")
    assert "ALWAYS OPEN" not in (render.build_site(weekdays, template) / "index.html").read_text(encoding="utf-8")


def test_edit_and_read_site_keep_one_handler(home):
    lead = make_lead()
    render.build_site(lead, make_template(home / "tpl"))

    page = render.read_site(lead)
    assert "magnum-contact" not in page

    render.edit_site(lead, page.replace("Ace Plumbing", "Ace Plumbing & Drain"))
    render.edit_site(lead, render.read_site(lead))
    saved = (paths.SITES / lead.slug / "index.html").read_text(encoding="utf-8")
    assert "Ace Plumbing & Drain" in saved
    assert saved.count('id="magnum-contact"') == 1


def test_unique_slug_adds_a_number_for_a_second_business(store):
    first = store.add_lead(Lead("plumber", "Ace Plumbing", "Reno, NV", "1"))
    twin = store.add_lead(Lead("plumber", "Ace  Plumbing!", "Reno, NV", "2"))
    assert render.unique_slug(store, first) == "ace-plumbing-reno-nv"
    store.update_lead(first.id, slug="ace-plumbing-reno-nv")

    assert render.unique_slug(store, first) == "ace-plumbing-reno-nv"
    assert render.unique_slug(store, twin) == "ace-plumbing-reno-nv-2"


def test_build_index_lists_built_sites_only(home):
    render.build_index([make_lead(name="A & B Plumbing"), make_lead(name="No Site Yet", slug="")])
    page = (paths.SITES / "index.html").read_text(encoding="utf-8")
    assert 'href="ace-plumbing-reno-nv/"' in page
    assert "A &amp; B Plumbing" in page
    assert "No Site Yet" not in page


def test_long_reviews_are_cut_at_a_sentence():
    from magnum.sites.render import _excerpt

    text = "Great work. " * 40
    cut = _excerpt(text, limit=100)

    assert len(cut) <= 100
    assert cut.endswith("Great work.")
    assert _excerpt("Short and sweet.") == "Short and sweet."
