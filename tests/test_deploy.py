import socket
import sys
import types

import pytest

from magnum import paths
from magnum.config import Config
from magnum.models import QUALIFIED, Lead, Template
from magnum.phases import deploy
from magnum.sites import hosting as hosting_module
from magnum.sites.cloudflare import CloudflareError
from magnum.sites.hosting import Hosting, HostingError
from test_render import MINIMAL


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def config():
    return Config(configured=True, port=free_port())


@pytest.fixture
def hosting(store, config):
    host = Hosting(store, config)
    yield host
    host.stop()


@pytest.fixture
def template(home, store):
    folder = home / "templates" / "plumber" / "harbor"
    folder.mkdir(parents=True)
    (folder / "index.html").write_text(MINIMAL, encoding="utf-8")
    return store.add_template(Template("plumber", "harbor", str(folder)))


def add_lead(store, name: str, **fields) -> Lead:
    lead = Lead("plumber", name, "Reno, NV", "(775) 555-0101", status=QUALIFIED, score=80, enriched=True, **fields)
    return store.add_lead(lead)


class FakeTunnel:
    starts = 0

    def __init__(self, port: int):
        self.port = port

    def start(self) -> str:
        FakeTunnel.starts += 1
        return "https://calm-river-demo.trycloudflare.com"

    def stop(self) -> None:
        pass


async def test_builds_and_hosts_qualified_leads(store, config, hosting, template):
    add_lead(store, "Ace Plumbing")
    add_lead(store, "Best Drains")
    store.add_lead(Lead("plumber", "Not Qualified", "Reno, NV", "3"))

    assert await deploy.run(store, config, hosting) == 2

    ace = store.lead_by_slug("ace-plumbing-reno-nv")
    assert ace.template == "harbor"
    assert ace.live_url == f"{hosting.local_url}/ace-plumbing-reno-nv/"
    assert (paths.SITES / "best-drains-reno-nv" / "index.html").is_file()
    assert "Ace Plumbing" in (paths.SITES / "index.html").read_text(encoding="utf-8")
    assert await deploy.run(store, config, hosting) == 0


async def test_limit_takes_the_best_leads_first(store, config, hosting, template):
    add_lead(store, "Fine Plumbing", rating=4.0, review_count=10)
    add_lead(store, "Great Plumbing", rating=4.9, review_count=300)

    assert await deploy.run(store, config, hosting, limit=1) == 1
    assert store.lead_by_slug("great-plumbing-reno-nv") is not None
    assert store.lead_by_slug("fine-plumbing-reno-nv") is None


async def test_no_template_builds_nothing(store, config, hosting):
    add_lead(store, "Ace Plumbing")
    assert await deploy.run(store, config, hosting) == 0


async def test_enrich_failure_still_builds_the_site(store, config, hosting, template, monkeypatch):
    async def broken_enrich(lead, *, headless=True):
        raise TimeoutError("maps did not load")

    monkeypatch.setitem(sys.modules, "magnum.maps.enrich", types.SimpleNamespace(enrich=broken_enrich))
    lead = add_lead(store, "Ace Plumbing", maps_url="https://maps.example/ace")
    store.update_lead(lead.id, enriched=False)

    assert await deploy.run(store, config, hosting) == 1
    assert (paths.SITES / "ace-plumbing-reno-nv" / "index.html").is_file()


async def test_enriched_fields_are_saved(store, config, hosting, template, monkeypatch):
    async def fake_enrich(lead, *, headless=True):
        lead.hours = {"Monday": "7 AM to 6 PM"}
        lead.enriched = True
        return lead

    monkeypatch.setitem(sys.modules, "magnum.maps.enrich", types.SimpleNamespace(enrich=fake_enrich))
    lead = add_lead(store, "Ace Plumbing", maps_url="https://maps.example/ace")
    store.update_lead(lead.id, enriched=False)

    await deploy.run(store, config, hosting)

    saved = store.get_lead(lead.id)
    assert saved.enriched is True
    assert saved.hours == {"Monday": "7 AM to 6 PM"}


async def test_public_host_failure_falls_back_to_local(store, config, hosting, template, monkeypatch):
    def no_tunnel(self):
        raise HostingError("cloudflared exited")

    monkeypatch.setattr(Hosting, "_open_tunnel", no_tunnel)
    config.hosting = "tunnel"
    add_lead(store, "Ace Plumbing")

    assert await deploy.run(store, config, hosting) == 1
    assert store.lead_by_slug("ace-plumbing-reno-nv").live_url.startswith("http://localhost:")


def test_local_hosting_publishes_the_local_url(hosting):
    assert hosting.publish() == hosting.local_url
    assert hosting.local_url.startswith("http://localhost:")
    assert hosting.public_url == ""


def test_tunnel_is_started_once_and_used_for_public_links(store, config, monkeypatch):
    monkeypatch.setattr(hosting_module, "Tunnel", FakeTunnel)
    FakeTunnel.starts = 0
    config.hosting = "tunnel"
    host = Hosting(store, config)
    lead = Lead("plumber", "Ace", "Reno, NV", "1", slug="ace-reno-nv")

    assert host.publish() == "https://calm-river-demo.trycloudflare.com"
    host.publish()
    assert isinstance(host._tunnel, FakeTunnel)
    assert host._tunnel.port == host._server.port
    assert host.url_for(lead) == "https://calm-river-demo.trycloudflare.com/ace-reno-nv/"
    assert host.url_for(lead, public=False) == f"{host.local_url}/ace-reno-nv/"

    host.stop()
    host.stop()
    assert host.public_url == ""


def test_cloudflare_publish_deploys_the_sites_folder(store, config, monkeypatch, capsys):
    deployed = []
    monkeypatch.setattr(hosting_module.cloudflare, "project_exists", lambda project: True)
    monkeypatch.setattr(
        hosting_module.cloudflare, "deploy", lambda project, folder: deployed.append((project, folder)) or "https://demo.pages.dev"
    )
    config.hosting, config.cloudflare_project = "cloudflare", "demo"
    host = Hosting(store, config)

    assert host.publish() == "https://demo.pages.dev"
    host.publish()
    host.stop()

    assert deployed == [("demo", paths.SITES)] * 2
    printed = " ".join(capsys.readouterr().out.split())
    assert printed.count("This deploy replaces what it serves") == 1


def test_cloudflare_errors_become_hosting_errors(store, config, monkeypatch):
    def not_logged_in(project):
        raise CloudflareError("Not logged in.")

    monkeypatch.setattr(hosting_module.cloudflare, "project_exists", not_logged_in)
    config.hosting, config.cloudflare_project = "cloudflare", "demo"
    host = Hosting(store, config)
    try:
        with pytest.raises(HostingError, match="Not logged in"):
            host.publish()
        config.cloudflare_project = ""
        with pytest.raises(HostingError, match="No Cloudflare Pages project"):
            host.publish()
    finally:
        host.stop()
