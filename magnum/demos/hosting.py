"""Local HTTP server for demo hosting."""

import http.server
import socketserver
import threading
import os
from pathlib import Path
from typing import Optional
import logging

from ..utils import open_in_browser

logger = logging.getLogger(__name__)


class DemoHTTPHandler(http.server.SimpleHTTPRequestHandler):
    """Custom HTTP handler that serves from demos directory."""

    def __init__(self, *args, directory=None, **kwargs):
        self.demos_directory = directory
        super().__init__(*args, directory=directory, **kwargs)

    def end_headers(self):
        """Add no-cache headers to prevent browser caching issues."""
        self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        super().end_headers()

    def send_error(self, code, message=None, explain=None):
        """Serve custom 404 page instead of default error."""
        if code == 404:
            # Try to serve custom 404 page
            error_page = Path(self.demos_directory) / "404.html"
            if error_page.exists():
                try:
                    self.send_response(404)
                    self.send_header("Content-type", "text/html; charset=utf-8")
                    self.end_headers()
                    with open(error_page, 'rb') as f:
                        self.wfile.write(f.read())
                    return
                except Exception:
                    pass  # Fall back to default error
        # Default error handling for non-404 or if custom page fails
        super().send_error(code, message, explain)

    def handle(self):
        """Handle requests with graceful error handling for connection issues."""
        try:
            super().handle()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            # Browser disconnected - this is normal, suppress the error
            pass

    def log_message(self, format, *args):
        """Suppress default logging."""
        pass


class DemoServer:
    """Local HTTP server for hosting demo websites."""

    def __init__(self, demos_dir: Path, port: int = 8000):
        self.demos_dir = demos_dir
        self.port = port
        self._server: Optional[socketserver.TCPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def base_url(self) -> str:
        """Get the base URL for the server."""
        return f"http://localhost:{self.port}"

    def start(self) -> bool:
        """Start the HTTP server in a background thread."""
        if self._server:
            return True  # Already running

        try:
            # Create handler with demos directory (serve directly from output folder)
            handler = lambda *args, **kwargs: DemoHTTPHandler(
                *args, directory=str(self.demos_dir), **kwargs
            )

            self._server = socketserver.TCPServer(("", self.port), handler)
            self._server.allow_reuse_address = True

            self._thread = threading.Thread(
                target=self._server.serve_forever,
                daemon=True,
                name="demo-http-server"
            )
            self._thread.start()

            logger.info(f"Demo server started at http://localhost:{self.port}")
            return True

        except OSError as e:
            if "Address already in use" in str(e):
                logger.warning(f"Port {self.port} already in use, server may already be running")
                return True
            logger.error(f"Failed to start demo server: {e}")
            return False

    def stop(self) -> None:
        """Stop the HTTP server."""
        if self._server:
            self._server.shutdown()
            self._server = None
            self._thread = None
            logger.info("Demo server stopped")

    def is_running(self) -> bool:
        """Check if the server is running."""
        return self._thread is not None and self._thread.is_alive()

    def open_demo(self, demo_url: str) -> None:
        """Open a demo URL in the default browser."""
        import time

        # Extract file path from URL to verify it exists
        # URL format: http://localhost:8000/{slug}/ (flat structure)
        url_parts = demo_url.replace(f"http://localhost:{self.port}/", "").rstrip('/')
        if url_parts:
            # Construct file path: demos_dir / slug / index.html (flat structure)
            file_path = self.demos_dir / url_parts / "index.html"

            # Wait up to 2 seconds for file to exist and have content
            max_wait = 2.0
            waited = 0.0
            while waited < max_wait:
                if file_path.exists() and file_path.stat().st_size > 0:
                    break
                time.sleep(0.1)
                waited += 0.1
        else:
            # Fallback delay if URL format unexpected
            time.sleep(0.5)

        open_in_browser(demo_url)

    def get_demo_url(self, slug: str) -> str:
        """Get the full URL for a demo (flat structure)."""
        return f"http://localhost:{self.port}/{slug}/"


class DemoHostingService:
    """High-level service for demo hosting."""

    def __init__(self, demos_dir: Path, port: int = 8000):
        self.server = DemoServer(demos_dir, port)
        self.demos_dir = demos_dir

    def ensure_running(self) -> bool:
        """Ensure the demo server is running."""
        if not self.server.is_running():
            return self.server.start()
        return True

    def get_demo_url(self, slug: str) -> str:
        """Get URL for a specific demo (flat structure)."""
        self.ensure_running()
        return self.server.get_demo_url(slug)

    def open_demo(self, demo_url: str) -> None:
        """Open a demo in the browser."""
        self.ensure_running()
        self.server.open_demo(demo_url)

    def stop(self) -> None:
        """Stop the hosting service."""
        self.server.stop()
