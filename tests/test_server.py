import http.client
import json
import socket

import pytest

from magnum import paths
from magnum.config import Config
from magnum.models import Lead
from magnum.sites import server as server_module
from magnum.sites.server import SiteServer


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def site(home, store):
    """A running server with one built site and one lead holding a payment link."""
    folder = paths.SITES / "ace-plumbing-reno-nv"
    folder.mkdir(parents=True)
    (folder / "index.html").write_text("<h1>Ace Plumbing</h1>", encoding="utf-8")
    (home / "secret.txt").write_text("not for the web", encoding="utf-8")
    store.add_lead(Lead("plumber", "Ace <Plumbing>", "Reno, NV", "1", slug="ace-plumbing-reno-nv", payment_ref="tok_abc123"))

    running = SiteServer(store, Config(port=free_port(), setup_fee_cents=14900, monthly_cents=3900))
    running.start()
    yield running
    running.stop()


def request(site, method, path, body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", site.port, timeout=5)
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    text = response.read().decode("utf-8")
    connection.close()
    return response, text


def post_json(site, path, payload):
    return request(site, "POST", path, json.dumps(payload), {"Content-Type": "application/json"})


def message(**changes):
    return {"slug": "ace-plumbing-reno-nv", "name": "Dana", "email": "dana@example.com", "message": "Leaky tap"} | changes


def test_serves_site_pages(site):
    response, text = request(site, "GET", "/ace-plumbing-reno-nv/")
    assert response.status == 200
    assert "Ace Plumbing" in text


def test_folder_without_index_is_not_listed(site):
    (paths.SITES / "ace-plumbing-reno-nv" / "photos").mkdir()
    response, _ = request(site, "GET", "/ace-plumbing-reno-nv/photos/")
    assert response.status == 404


@pytest.mark.parametrize(
    "path",
    ["/../secret.txt", "/..%2fsecret.txt", "/%2e%2e/secret.txt", "/..%5csecret.txt", "/ace-plumbing-reno-nv/../../secret.txt"],
)
def test_path_traversal_is_rejected(site, path):
    response, text = request(site, "GET", path)
    assert response.status in (301, 404)
    assert "not for the web" not in text


def test_symlink_out_of_the_sites_folder_is_rejected(site, home):
    link = paths.SITES / "escape.txt"
    try:
        link.symlink_to(home / "secret.txt")
    except OSError:
        pytest.skip("symlinks need extra rights on this machine")
    response, text = request(site, "GET", "/escape.txt")
    assert response.status == 404
    assert "not for the web" not in text


def test_contact_form_message_lands_in_the_store(site, store):
    response, text = post_json(site, "/api/contact", message(phone="555-0100", service="Leak Repair"))

    assert response.status == 200
    assert json.loads(text) == {"ok": True}
    saved = store.messages("ace-plumbing-reno-nv")[0]
    assert (saved.name, saved.email, saved.phone) == ("Dana", "dana@example.com", "555-0100")
    assert saved.message == "[Leak Repair] Leaky tap"


@pytest.mark.parametrize(
    "payload, status",
    [
        (message(email=""), 400),
        (message(message="   "), 400),
        (message(slug="no-such-site"), 404),
        (message(slug="../secret"), 404),
        (["not", "an", "object"], 400),
    ],
)
def test_contact_form_rejects_bad_payloads(site, store, payload, status):
    response, _ = post_json(site, "/api/contact", payload)
    assert response.status == status
    assert store.messages("ace-plumbing-reno-nv") == []


def test_contact_form_rejects_broken_json_and_oversized_bodies(site, store):
    response, _ = request(site, "POST", "/api/contact", "{not json")
    assert response.status == 400

    huge = json.dumps(message(message="x" * (server_module.MAX_BODY_BYTES + 1)))
    response, _ = request(site, "POST", "/api/contact", huge)
    assert response.status == 413
    assert store.messages("ace-plumbing-reno-nv") == []


def test_long_fields_are_cut_to_their_limit(site, store):
    post_json(site, "/api/contact", message(name="n" * 1000))
    assert len(store.messages("ace-plumbing-reno-nv")[0].name) == server_module.FIELD_LIMITS["name"]


def test_checkout_page_shows_prices_and_test_mode(site):
    response, text = request(site, "GET", "/checkout/tok_abc123")
    assert response.status == 200
    assert "Test mode: no real payment" in text
    assert "Ace &lt;Plumbing&gt;" in text
    assert "$149.00" in text
    assert "$39.00 per month after 30 days free" in text


def test_paying_marks_the_lead_paid(site, store):
    response, _ = request(site, "POST", "/checkout/tok_abc123/pay", "")
    assert response.status == 303
    assert response.getheader("Location") == "/checkout/tok_abc123"
    assert store.lead_by_payment_ref("tok_abc123").paid is True

    _, text = request(site, "GET", "/checkout/tok_abc123")
    assert "Payment received" in text


def test_unknown_checkout_token_is_404(site, store):
    store.add_lead(Lead("plumber", "No Link Yet", "Reno, NV", "2"))
    for method, path in (("GET", "/checkout/nope"), ("POST", "/checkout/nope/pay"), ("GET", "/checkout/"), ("POST", "/checkout//pay")):
        response, _ = request(site, method, path, "" if method == "POST" else None)
        assert response.status == 404
    assert all(not lead.paid for lead in store.leads("plumber"))


def test_takes_the_next_port_when_the_first_is_busy(site, store):
    second = SiteServer(store, Config(port=site.port))
    try:
        assert second.start() == site.port + 1
    finally:
        second.stop()


def test_stop_twice_is_fine(home, store):
    running = SiteServer(store, Config(port=free_port()))
    running.start()
    running.stop()
    running.stop()
