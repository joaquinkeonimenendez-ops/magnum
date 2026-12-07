"""Payment links for a lead: Stripe test mode when a key is set, a simulated checkout otherwise.

Stripe is called over plain HTTPS and polled for completed checkouts, so there
is no SDK, no webhook and no Stripe CLI to set up.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

import httpx

from magnum.config import Config
from magnum.models import Lead
from magnum.store import Store

if TYPE_CHECKING:
    from magnum.sites.hosting import Hosting

STRIPE_API = "https://api.stripe.com/v1"
TEST_KEY_PREFIXES = ("sk_test_", "rk_test_")
TRIAL_DAYS = 30
TIMEOUT_SECONDS = 20


class CheckoutError(Exception):
    """Something the salesperson should read: a rejected key, a Stripe error, no connection."""


def create_payment_link(
    lead: Lead, config: Config, hosting: Hosting, *, client: httpx.Client | None = None
) -> tuple[str, str]:
    """Returns (url, ref). ref is the Stripe payment link id, or the simulated checkout token."""
    if not config.stripe_key:
        token = secrets.token_hex(8)
        return f"{hosting.local_url}/checkout/{token}", token

    _require_test_key(config.stripe_key)
    with client or _stripe_client(config.stripe_key) as stripe:
        product = _post(stripe, "/products", {"name": f"{lead.name} Website"})
        price = {"product": product["id"], "currency": "usd"}
        setup = _post(stripe, "/prices", {**price, "unit_amount": config.setup_fee_cents})
        monthly = _post(
            stripe, "/prices", {**price, "unit_amount": config.monthly_cents, "recurring[interval]": "month"}
        )
        # the one-time price is charged at checkout, the monthly one starts after the trial
        link = _post(
            stripe,
            "/payment_links",
            {
                "line_items[0][price]": setup["id"],
                "line_items[0][quantity]": 1,
                "line_items[1][price]": monthly["id"],
                "line_items[1][quantity]": 1,
                "subscription_data[trial_period_days]": TRIAL_DAYS,
                "subscription_data[description]": f"Website hosting for {lead.name}",
                "metadata[lead_id]": lead.id,
                "metadata[slug]": lead.slug,
            },
        )
    return link["url"], link["id"]


def is_paid(lead: Lead, config: Config, store: Store, *, client: httpx.Client | None = None) -> bool:
    """True once the checkout was completed. A Stripe payment is saved to the store when first seen."""
    saved = store.get_lead(lead.id)
    if saved is None:
        return False
    if saved.paid:
        return True
    # simulated checkouts are marked paid by the local server, so the store is the whole answer
    if not saved.payment_ref.startswith("plink_") or not config.stripe_key:
        return False

    _require_test_key(config.stripe_key)
    with client or _stripe_client(config.stripe_key) as stripe:
        sessions = _get(
            stripe, "/checkout/sessions", {"payment_link": saved.payment_ref, "status": "complete", "limit": 1}
        )
    if not sessions.get("data"):
        return False
    store.update_lead(saved.id, paid=True)
    return True


def _require_test_key(key: str) -> None:
    if not key.startswith(TEST_KEY_PREFIXES):
        raise CheckoutError(
            "This demo only takes Stripe test keys (sk_test_... or rk_test_...). "
            "Remove the live key to use the simulated checkout."
        )


def _stripe_client(key: str) -> httpx.Client:
    return httpx.Client(headers={"Authorization": f"Bearer {key}"}, timeout=TIMEOUT_SECONDS)


def _post(stripe: httpx.Client, path: str, form: dict[str, object]) -> dict:
    return _send(stripe, "POST", path, data=form)


def _get(stripe: httpx.Client, path: str, query: dict[str, object]) -> dict:
    return _send(stripe, "GET", path, params=query)


def _send(stripe: httpx.Client, method: str, path: str, **body: dict[str, object]) -> dict:
    try:
        response = stripe.request(method, STRIPE_API + path, **body)
    except httpx.HTTPError as error:
        raise CheckoutError(f"Could not reach Stripe: {error}") from error
    if response.is_error:
        raise CheckoutError(f"Stripe said no ({response.status_code}): {_error_message(response)}")
    return response.json()


def _error_message(response: httpx.Response) -> str:
    try:
        return response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return response.text[:200] or "no details given"
