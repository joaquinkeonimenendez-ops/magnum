import pytest

from magnum.models import DISQUALIFIED, QUALIFIED, SOLD, Lead, Template
from magnum.sites import rotation


@pytest.fixture
def built(monkeypatch):
    """Stands in for the real renderer and records (slug, template name) for every rebuild."""
    calls = []
    monkeypatch.setattr(rotation, "build_site", lambda lead, template: calls.append((lead.slug, template.name)))
    return calls


def add_lead(store, name: str, template: str, status: str = QUALIFIED, slug: str | None = None) -> Lead:
    slug = name.lower().replace(" ", "-") if slug is None else slug
    lead = Lead("plumber", name, "Tacoma, WA", "(253) 555-0100", status=status, template=template, slug=slug)
    return store.add_lead(lead)


def add_templates(store, *names: str) -> None:
    for name in names:
        store.add_template(Template("plumber", name, f"/templates/{name}"))


def test_sold_design_is_retired_and_other_leads_move_to_the_next_one(store, built):
    add_templates(store, "harbor", "copper", "slate")
    buyer = add_lead(store, "Buyer Plumbing", "harbor")
    add_lead(store, "Second Plumbing", "harbor")
    add_lead(store, "Third Plumbing", "harbor")
    store.update_lead(buyer.id, status=SOLD)

    moved = rotation.on_sale(store, buyer)

    assert sorted(lead.name for lead in moved) == ["Second Plumbing", "Third Plumbing"]
    assert all(lead.template == "copper" for lead in moved)
    assert sorted(built) == [("second-plumbing", "copper"), ("third-plumbing", "copper")]
    assert {t.name: (t.status, t.sold_to) for t in store.templates("plumber", None)} == {
        "harbor": ("retired", "Buyer Plumbing"),
        "copper": ("ready", ""),
        "slate": ("ready", ""),
    }
    assert store.get_lead(buyer.id).template == "harbor"
    assert {l.template for l in store.leads("plumber", [QUALIFIED])} == {"copper"}


def test_leads_on_another_design_sold_leads_and_leads_without_a_site_stay_put(store, built):
    add_templates(store, "harbor", "copper")
    buyer = add_lead(store, "Buyer Plumbing", "harbor", status=SOLD)
    on_other_design = add_lead(store, "Copper Plumbing", "copper")
    earlier_sale = add_lead(store, "Earlier Sale Plumbing", "harbor", status=SOLD)
    no_site = add_lead(store, "No Site Plumbing", "", status=DISQUALIFIED, slug="")

    moved = rotation.on_sale(store, buyer)

    assert moved == []
    assert built == []
    assert store.get_lead(on_other_design.id).template == "copper"
    assert store.get_lead(earlier_sale.id).template == "harbor"
    assert store.get_lead(no_site.id).template == ""


def test_with_no_other_design_ready_everyone_keeps_theirs(store, built):
    add_templates(store, "harbor")
    buyer = add_lead(store, "Buyer Plumbing", "harbor", status=SOLD)
    other = add_lead(store, "Second Plumbing", "harbor")

    moved = rotation.on_sale(store, buyer)

    assert moved == []
    assert built == []
    assert store.get_lead(other.id).template == "harbor"
    assert store.templates("plumber", None)[0].sold_to == "Buyer Plumbing"


def test_lead_without_a_site_changes_nothing(store, built):
    add_templates(store, "harbor")
    buyer = add_lead(store, "Buyer Plumbing", "", slug="")

    assert rotation.on_sale(store, buyer) == []
    assert store.templates("plumber")[0].name == "harbor"
