"""One object the phases talk to for hosting: local server, optional public URL."""

from __future__ import annotations

from magnum import paths
from magnum.config import Config
from magnum.models import Lead
from magnum.sites import cloudflare
from magnum.sites.cloudflare import CloudflareError
from magnum.sites.server import SiteServer
from magnum.sites.tunnel import Tunnel, TunnelError
from magnum.store import Store
from magnum.ui import console as ui


class HostingError(Exception):
    """The sites could not be served or made public."""


class Hosting:
    def __init__(self, store: Store, config: Config):
        self.store = store
        self.config = config
        self.local_url = ""
        self.public_url = ""
        self._server = SiteServer(store, config)
        self._tunnel: Tunnel | None = None
        self._warned_about_replacing = False

    def start(self) -> None:
        """Bring the local server up. Safe to call again."""
        try:
            port = self._server.start()
        except OSError as error:
            raise HostingError(f"Could not start the local site server: {error}") from error
        self.local_url = f"http://localhost:{port}"

    def publish(self) -> str:
        """Make what is in paths.SITES reachable per config.hosting and return the base URL to open."""
        self.start()
        if self.config.hosting == "tunnel":
            self.public_url = self._open_tunnel()
        elif self.config.hosting == "cloudflare":
            self.public_url = self._deploy_to_pages()
        return self.public_url or self.local_url

    def _open_tunnel(self) -> str:
        if self._tunnel is None:
            self._tunnel = Tunnel(self._server.port)
        try:
            return self._tunnel.start()
        except TunnelError as error:
            raise HostingError(str(error)) from error

    def _deploy_to_pages(self) -> str:
        project = self.config.cloudflare_project
        if not project:
            raise HostingError("No Cloudflare Pages project is set. Run setup to pick one.")
        try:
            if not self._warned_about_replacing and cloudflare.project_exists(project):
                ui.warn(f"Cloudflare Pages project '{project}' already exists. This deploy replaces what it serves.")
            self._warned_about_replacing = True
            return cloudflare.deploy(project, paths.SITES)
        except CloudflareError as error:
            raise HostingError(str(error)) from error

    def url_for(self, lead: Lead, public: bool = True) -> str:
        base = self.public_url if public and self.public_url else self.local_url
        return f"{base}/{lead.slug}/"

    def stop(self) -> None:
        if self._tunnel:
            self._tunnel.stop()
            self._tunnel = None
        self._server.stop()
        self.public_url = ""
