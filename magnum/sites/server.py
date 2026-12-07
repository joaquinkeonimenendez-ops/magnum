"""Local web server: the built sites, the contact form endpoint and the simulated checkout."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from magnum import paths
from magnum.config import Config
from magnum.models import Message
from magnum.sites.checkout_page import checkout_page
from magnum.store import Store

HOST = "127.0.0.1"
PORT_TRIES = 50
MAX_BODY_BYTES = 16 * 1024
FIELD_LIMITS = {"name": 200, "email": 200, "phone": 50, "service": 100, "message": 5000}
SLUG = re.compile(r"[a-z0-9-]+")
CHECKOUT = re.compile(r"/checkout/([A-Za-z0-9_-]+)(/pay)?")


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # on Windows SO_REUSEADDR lets two processes bind the same port, which would hide a busy port
    allow_reuse_address = os.name != "nt"

    def __init__(self, address: tuple[str, int], handler: type, store: Store, config: Config):
        super().__init__(address, handler)
        self.store = store
        self.config = config

    def handle_error(self, request: object, client_address: object) -> None:
        # browsers drop connections all the time, that is not worth a traceback in the terminal
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)


class _Handler(SimpleHTTPRequestHandler):
    server: _Server

    def log_message(self, format: str, *args: object) -> None:
        # the terminal belongs to the phase output and the sales console
        pass

    def end_headers(self) -> None:
        # sites get re-rendered and edited while the browser is open
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def send_head(self):
        root = Path(self.directory).resolve()
        target = Path(self.translate_path(self.path)).resolve()
        if not target.is_relative_to(root):
            self.send_error(HTTPStatus.NOT_FOUND)
            return None
        return super().send_head()

    def list_directory(self, path: str):
        self.send_error(HTTPStatus.NOT_FOUND)
        return None

    def do_GET(self) -> None:
        checkout = CHECKOUT.fullmatch(self.path.split("?")[0].rstrip("/"))
        if checkout and not checkout.group(2):
            self._show_checkout(checkout.group(1))
            return
        super().do_GET()

    def do_POST(self) -> None:
        path = self.path.split("?")[0].rstrip("/")
        checkout = CHECKOUT.fullmatch(path)
        if path == "/api/contact":
            self._save_message()
        elif checkout and checkout.group(2):
            self._pay(checkout.group(1))
        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    def _send(self, status: HTTPStatus, body: str, content_type: str) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, status: HTTPStatus, **payload: object) -> None:
        self._send(status, json.dumps(payload), "application/json")

    def _read_json(self) -> dict | None:
        """The request body as a dict, or None after answering with the reason it was refused."""
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send_json(HTTPStatus.LENGTH_REQUIRED, error="Content-Length is required")
            return None
        if length > MAX_BODY_BYTES:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, error="message is too large")
            return None
        try:
            payload = json.loads(self.rfile.read(max(length, 0)))
        except (json.JSONDecodeError, UnicodeDecodeError):
            payload = None
        if not isinstance(payload, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, error="expected a JSON object")
            return None
        return payload

    def _save_message(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        fields = {name: str(payload.get(name) or "").strip()[:limit] for name, limit in FIELD_LIMITS.items()}
        if not (fields["name"] and fields["email"] and fields["message"]):
            self._send_json(HTTPStatus.BAD_REQUEST, error="name, email and message are required")
            return
        slug = str(payload.get("slug") or "")
        if not SLUG.fullmatch(slug) or not (Path(self.directory) / slug / "index.html").is_file():
            self._send_json(HTTPStatus.NOT_FOUND, error="unknown site")
            return
        if fields["service"]:
            fields["message"] = f"[{fields['service']}] {fields['message']}"
        self.server.store.add_message(
            Message(slug=slug, name=fields["name"], email=fields["email"], phone=fields["phone"], message=fields["message"])
        )
        self._send_json(HTTPStatus.OK, ok=True)

    def _show_checkout(self, token: str) -> None:
        lead = self.server.store.lead_by_payment_ref(token)
        if lead is None:
            self.send_error(HTTPStatus.NOT_FOUND, "This payment link does not exist")
            return
        self._send(HTTPStatus.OK, checkout_page(lead, self.server.config, token), "text/html")

    def _pay(self, token: str) -> None:
        lead = self.server.store.lead_by_payment_ref(token)
        if lead is None:
            self.send_error(HTTPStatus.NOT_FOUND, "This payment link does not exist")
            return
        self.server.store.update_lead(lead.id, paid=True)
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", f"/checkout/{token}")
        self.send_header("Content-Length", "0")
        self.end_headers()


class SiteServer:
    """Serves paths.SITES on localhost from a background thread."""

    def __init__(self, store: Store, config: Config):
        self.store = store
        self.config = config
        self.port = 0
        self._httpd: _Server | None = None

    def start(self) -> int:
        """Start serving and return the port, the next free one if config.port is taken."""
        if self._httpd:
            return self.port
        paths.SITES.mkdir(parents=True, exist_ok=True)
        handler = partial(_Handler, directory=str(paths.SITES))
        self._httpd = self._bind(handler)
        self.port = self._httpd.server_address[1]
        # the default half second poll is how long every stop() would wait
        serve = partial(self._httpd.serve_forever, poll_interval=0.05)
        threading.Thread(target=serve, name="site-server", daemon=True).start()
        return self.port

    def _bind(self, handler: partial) -> _Server:
        for port in range(self.config.port, self.config.port + PORT_TRIES):
            try:
                return _Server((HOST, port), handler, self.store, self.config)
            except OSError:
                continue  # taken, try the next one
        raise OSError(f"No free port between {self.config.port} and {self.config.port + PORT_TRIES - 1}")

    def stop(self) -> None:
        if not self._httpd:
            return
        self._httpd.shutdown()
        self._httpd.server_close()
        self._httpd = None
