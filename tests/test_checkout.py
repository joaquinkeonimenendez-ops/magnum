from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from magnum.config import Config
from magnum.models import QUALIFIED, Lead
from magnum.payments import checkout

HOSTING = SimpleNamespace(local_url="http://localhost:8787")


def make_lead(store, **changes) -> Lead:
    lead = Lead("plumber", "Harbor Plumbing", "Tacoma, WA", "(253) 555-0142", status=QUALIFIED, slug="harbor-plumbing")
    for name, value in changes.items():
        setattr(lead, name, value)
    return store.add_lead(lead)


def stripe_config() -> Config:
    return Config(stripe_api_key="sk_test_abc123")


def fake_stripe(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def no_env_key(monkeypatch):
    monkeypatch.delenv("STRIPE_API_KEY", raising=False)


def test_without_a_key_the_link_points_at_the_local_simulated_checkout(store):
    lead = make_lead(store)

    url, ref = checkout.create_payment_link(lead, Config(), HOSTING)

    assert url == f"http://localhost:8787/checkout/{ref}"
    assert len(ref) == 16


def test_simulated_payment_is_whatever_the_store_says(store):
    lead = make_lead(store, payment_ref="abc123")
    assert checkout.is_paid(lead, Config(), store) is False

    store.update_lead(lead.id, paid=True)

    assert checkout.is_paid(lead, Config(), store) is True


def test_stripe_link_has_setup_fee_monthly_price_and_trial(store):
    lead = make_lead(store)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        calls.append((request.method, request.url.path, form))
        if request.url.path == "/v1/products":
            return httpx.Response(200, json={"id": "prod_1"})
        if request.url.path == "/v1/prices":
            return httpx.Response(200, json={"id": "price_monthly" if "recurring[interval]" in form else "price_setup"})
        return httpx.Response(200, json={"id": "plink_1", "url": "https://buy.stripe.com/test_abc"})

    url, ref = checkout.create_payment_link(lead, stripe_config(), HOSTING, client=fake_stripe(handler))

    assert (url, ref) == ("https://buy.stripe.com/test_abc", "plink_1")
    assert [path for _, path, _ in calls] == ["/v1/products", "/v1/prices", "/v1/prices", "/v1/payment_links"]
    assert all(method == "POST" for method, _, _ in calls)
    product, setup, monthly, link = (form for _, _, form in calls)
    assert product == {"name": "Harbor Plumbing Website"}
    assert setup == {"product": "prod_1", "currency": "usd", "unit_amount": "9900"}
    assert monthly == {"product": "prod_1", "currency": "usd", "unit_amount": "2900", "recurring[interval]": "month"}
    assert link["line_items[0][price]"] == "price_setup"
    assert link["line_items[1][price]"] == "price_monthly"
    assert link["line_items[0][quantity]"] == link["line_items[1][quantity]"] == "1"
    assert link["subscription_data[trial_period_days]"] == "30"
    assert link["metadata[slug]"] == "harbor-plumbing"


def test_real_client_sends_the_key_as_bearer_auth():
    client = checkout._stripe_client("sk_test_abc123")
    assert client.headers["Authorization"] == "Bearer sk_test_abc123"
    client.close()


@pytest.mark.parametrize("key", ["sk_live_abc123", "rk_live_abc123", "pk_test_abc123"])
def test_anything_but_a_test_secret_key_is_refused_before_any_request(store, key):
    lead = make_lead(store, payment_ref="plink_1")
    config = Config(stripe_api_key=key)

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request should be sent with a live key")

    with pytest.raises(checkout.CheckoutError, match="only takes Stripe test keys"):
        checkout.create_payment_link(lead, config, HOSTING, client=fake_stripe(handler))
    with pytest.raises(checkout.CheckoutError, match="only takes Stripe test keys"):
        checkout.is_paid(lead, config, store, client=fake_stripe(handler))


def test_stripe_error_becomes_a_short_message(store):
    lead = make_lead(store)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"type": "invalid_request_error", "message": "Invalid API Key provided"}})

    with pytest.raises(checkout.CheckoutError) as raised:
        checkout.create_payment_link(lead, stripe_config(), HOSTING, client=fake_stripe(handler))

    assert str(raised.value) == "Stripe said no (401): Invalid API Key provided"


def test_no_connection_becomes_a_short_message(store):
    lead = make_lead(store)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("name resolution failed")

    with pytest.raises(checkout.CheckoutError, match="Could not reach Stripe"):
        checkout.create_payment_link(lead, stripe_config(), HOSTING, client=fake_stripe(handler))


def test_stripe_payment_is_found_by_polling_sessions_and_saved(store):
    lead = make_lead(store, payment_ref="plink_1")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, dict(request.url.params)))
        return httpx.Response(200, json={"object": "list", "data": [{"id": "cs_test_1", "status": "complete"}]})

    assert checkout.is_paid(lead, stripe_config(), store, client=fake_stripe(handler)) is True

    assert seen == [("GET", "/v1/checkout/sessions", {"payment_link": "plink_1", "status": "complete", "limit": "1"})]
    assert store.get_lead(lead.id).paid is True
    # once saved, Stripe is not asked again
    assert checkout.is_paid(lead, stripe_config(), store, client=fake_stripe(handler)) is True
    assert len(seen) == 1


def test_stripe_link_with_no_completed_session_is_not_paid(store):
    lead = make_lead(store, payment_ref="plink_1")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"object": "list", "data": []})

    assert checkout.is_paid(lead, stripe_config(), store, client=fake_stripe(handler)) is False
    assert store.get_lead(lead.id).paid is False
