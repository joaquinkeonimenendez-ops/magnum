"""Design rotation: a sold design belongs to its buyer, everyone else moves to the next one."""

from __future__ import annotations

from magnum.models import SOLD, Lead
from magnum.sites.render import build_site
from magnum.store import Store


def on_sale(store: Store, lead: Lead) -> list[Lead]:
    """Retire the design `lead` bought and re-render the unsold leads that were using it.

    Returns the leads that moved. With no other design ready they keep theirs and nothing moves.
    """
    sold_design = lead.template
    if not sold_design:
        return []
    store.retire_template(lead.business_type, sold_design, sold_to=lead.name)

    ready = store.templates(lead.business_type)
    if not ready:
        return []
    replacement = ready[0]

    moved = []
    for other in store.leads(lead.business_type):
        if other.id == lead.id or other.status == SOLD:
            continue
        if other.template != sold_design or not other.slug:
            continue
        build_site(other, replacement)
        store.update_lead(other.id, template=replacement.name)
        other.template = replacement.name
        moved.append(other)
    return moved
