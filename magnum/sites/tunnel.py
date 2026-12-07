"""Public URL for the local server through a Cloudflare quick tunnel. No account needed."""

from __future__ import annotations

import atexit
import platform
import re
import shutil
import socket
import subprocess
import tarfile
import threading
import time
from collections import deque
from pathlib import Path

import httpx

from magnum import paths
from magnum.ui.console import say

RELEASES = "https://github.com/cloudflare/cloudflared/releases/latest/download"
ASSETS = {
    ("Windows", "amd64"): "cloudflared-windows-amd64.exe",
    ("Windows", "arm64"): "cloudflared-windows-amd64.exe",  # no arm build, Windows emulates x64
    ("Linux", "amd64"): "cloudflared-linux-amd64",
    ("Linux", "arm64"): "cloudflared-linux-arm64",
    ("Darwin", "amd64"): "cloudflared-darwin-amd64.tgz",
    ("Darwin", "arm64"): "cloudflared-darwin-arm64.tgz",
}
ARCHITECTURES = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64"}

PUBLIC_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
CONNECTED = "Registered tunnel connection"
START_TIMEOUT = 45.0
DNS_TIMEOUT = 30.0


class TunnelError(Exception):
    """The public tunnel could not be opened: no download, cloudflared quit, or no URL in time."""


def _asset(system: str, machine: str) -> str:
    arch = ARCHITECTURES.get(machine.lower())
    asset = ASSETS.get((system, arch or ""))
    if not asset:
        raise TunnelError(f"No cloudflared download for {system} {machine}. Install cloudflared and try again.")
    return asset


def _download(asset: str, target: Path) -> None:
    # built under a .part name and moved into place, so an interrupted download is never run
    partial = target.with_name(target.name + ".part")
    try:
        with httpx.Client(follow_redirects=True, timeout=60) as client:
            with client.stream("GET", f"{RELEASES}/{asset}") as response:
                response.raise_for_status()
                with partial.open("wb") as file:
                    for chunk in response.iter_bytes():
                        file.write(chunk)
        if asset.endswith(".tgz"):
            _unpack(partial)
    except (httpx.HTTPError, tarfile.TarError, KeyError) as error:
        partial.unlink(missing_ok=True)
        raise TunnelError(f"Could not download cloudflared: {error}") from error
    partial.chmod(0o755)
    partial.replace(target)


def _unpack(archive_file: Path) -> None:
    """The macOS release is a .tgz: swap the archive for the cloudflared binary inside it."""
    with tarfile.open(archive_file) as archive:
        member = archive.extractfile("cloudflared")
        if member is None:
            raise tarfile.ReadError("the archive has no cloudflared binary")
        binary = member.read()
    archive_file.write_bytes(binary)


def ensure_binary() -> Path:
    """Path to cloudflared: the one on PATH, or a copy downloaded once into paths.BIN."""
    installed = shutil.which("cloudflared")
    if installed:
        return Path(installed)
    asset = _asset(platform.system(), platform.machine())
    target = paths.BIN / ("cloudflared.exe" if asset.endswith(".exe") else "cloudflared")
    if not target.exists():
        say("Downloading cloudflared for the public tunnel (one time, about 60 MB)...")
        paths.BIN.mkdir(parents=True, exist_ok=True)
        _download(asset, target)
    return target


def _command(binary: Path, port: int) -> list[str]:
    return [str(binary), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"]


def _wait_for_dns(url: str, timeout: float = DNS_TIMEOUT) -> None:
    """A new trycloudflare.com name takes a few seconds to resolve. Give up quietly, the tunnel is up either way."""
    host = url.removeprefix("https://")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            socket.getaddrinfo(host, 443)
            return
        except socket.gaierror:
            time.sleep(2)


class Tunnel:
    def __init__(self, port: int):
        self.port = port
        self.url = ""
        self._process: subprocess.Popen[str] | None = None
        self._connected = False
        self._log: deque[str] = deque(maxlen=8)

    def start(self, timeout: float = START_TIMEOUT) -> str:
        """Open the tunnel and return its https URL once Cloudflare has connected it."""
        if self._process and self._process.poll() is None:
            return self.url
        self.url = ""
        self._connected = False
        command = _command(ensure_binary(), self.port)
        try:
            self._process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as error:
            raise TunnelError(f"Could not run cloudflared: {error}") from error
        atexit.register(self.stop)
        settled = threading.Event()
        threading.Thread(target=self._watch, args=(self._process, settled), name="tunnel-log", daemon=True).start()

        settled.wait(timeout)
        if self._connected:
            _wait_for_dns(self.url)
            return self.url
        # the log closing without a connection means cloudflared quit
        reason = "cloudflared exited" if settled.is_set() else f"no public URL after {timeout:.0f}s"
        log = "\n".join(self._log)
        self.stop()
        if "status 429" in log:
            # cloudflare caps how many free tunnels one address can open in a short while
            raise TunnelError("Cloudflare is rate limiting free tunnels from this network. Try again in a few minutes.")
        raise TunnelError(f"Could not open the public tunnel ({reason}).\n{log}".rstrip())

    def _watch(self, process: subprocess.Popen[str], settled: threading.Event) -> None:
        """Read cloudflared's log: pick out the URL, then keep draining so the pipe never fills."""
        for line in process.stderr or ():
            self._log.append(line.rstrip())
            found = PUBLIC_URL.search(line)
            if found and not self.url:
                self.url = found.group()
            if self.url and CONNECTED in line:
                self._connected = True
                settled.set()
        settled.set()

    def stop(self) -> None:
        process, self._process = self._process, None
        self.url = ""
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
