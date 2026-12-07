import io
import sys
import tarfile
import threading

import httpx
import pytest

from magnum import paths
from magnum.sites import tunnel
from magnum.sites.tunnel import Tunnel, TunnelError

FAKE_CLOUDFLARED = """
import sys, time
print("INF Requesting new quick Tunnel on trycloudflare.com...", file=sys.stderr)
print("INF |  https://calm-river-demo.trycloudflare.com  |", file=sys.stderr)
print("INF Registered tunnel connection connIndex=0", file=sys.stderr, flush=True)
time.sleep(60)
"""


def fake_binary(monkeypatch, script: str) -> None:
    monkeypatch.setattr(tunnel, "ensure_binary", lambda: sys.executable)
    monkeypatch.setattr(tunnel, "_command", lambda binary, port: [binary, "-c", script])
    monkeypatch.setattr(tunnel, "_wait_for_dns", lambda url: None)


@pytest.mark.parametrize(
    "system, machine, asset",
    [
        ("Windows", "AMD64", "cloudflared-windows-amd64.exe"),
        ("Linux", "x86_64", "cloudflared-linux-amd64"),
        ("Linux", "aarch64", "cloudflared-linux-arm64"),
        ("Darwin", "x86_64", "cloudflared-darwin-amd64.tgz"),
        ("Darwin", "arm64", "cloudflared-darwin-arm64.tgz"),
    ],
)
def test_release_asset_per_platform(system, machine, asset):
    assert tunnel._asset(system, machine) == asset


def test_unsupported_platform_says_what_to_do():
    with pytest.raises(TunnelError, match="Install cloudflared"):
        tunnel._asset("FreeBSD", "riscv64")


def test_binary_on_path_wins(home, monkeypatch):
    monkeypatch.setattr(tunnel.shutil, "which", lambda name: "/usr/local/bin/cloudflared")
    assert tunnel.ensure_binary().name == "cloudflared"
    assert not any(paths.BIN.iterdir())


def test_downloaded_binary_is_reused(home, monkeypatch):
    monkeypatch.setattr(tunnel.shutil, "which", lambda name: None)
    monkeypatch.setattr(tunnel.platform, "system", lambda: "Linux")
    monkeypatch.setattr(tunnel.platform, "machine", lambda: "x86_64")
    downloads = []

    def fake_download(asset, target):
        downloads.append(asset)
        target.write_bytes(b"binary")

    monkeypatch.setattr(tunnel, "_download", fake_download)

    assert tunnel.ensure_binary() == paths.BIN / "cloudflared"
    assert tunnel.ensure_binary() == paths.BIN / "cloudflared"
    assert downloads == ["cloudflared-linux-amd64"]


def test_macos_download_is_unpacked_from_the_archive(home, monkeypatch):
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        info = tarfile.TarInfo("cloudflared")
        info.size = 6
        tar.addfile(info, io.BytesIO(b"binary"))
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=archive.getvalue()))
    real_client = httpx.Client
    monkeypatch.setattr(tunnel.httpx, "Client", lambda **options: real_client(transport=transport, **options))

    target = paths.BIN / "cloudflared"
    tunnel._download("cloudflared-darwin-arm64.tgz", target)

    assert target.read_bytes() == b"binary"
    assert [path.name for path in paths.BIN.iterdir()] == ["cloudflared"]


def test_failed_download_leaves_nothing_behind(home, monkeypatch):
    transport = httpx.MockTransport(lambda request: httpx.Response(404))
    real_client = httpx.Client
    monkeypatch.setattr(tunnel.httpx, "Client", lambda **options: real_client(transport=transport, **options))
    with pytest.raises(TunnelError, match="Could not download"):
        tunnel._download("cloudflared-linux-amd64", paths.BIN / "cloudflared")
    assert not any(paths.BIN.iterdir())


def test_log_reader_waits_for_the_connection_line():
    class Process:
        stderr = [
            "INF Requesting new quick Tunnel on trycloudflare.com...\n",
            "INF |  https://calm-river-demo.trycloudflare.com  |\n",
        ]

    quick = Tunnel(8787)
    quick._watch(Process(), threading.Event())
    assert quick.url == "https://calm-river-demo.trycloudflare.com"
    assert quick._connected is False

    Process.stderr = Process.stderr + ["INF Registered tunnel connection connIndex=0\n"]
    quick._watch(Process(), threading.Event())
    assert quick._connected is True


def test_dns_wait_retries_until_the_name_resolves(monkeypatch):
    answers = iter([tunnel.socket.gaierror(), tunnel.socket.gaierror(), []])
    lookups = []

    def fake_lookup(host, port):
        lookups.append(host)
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(tunnel.socket, "getaddrinfo", fake_lookup)
    monkeypatch.setattr(tunnel.time, "sleep", lambda seconds: None)

    tunnel._wait_for_dns("https://calm-river-demo.trycloudflare.com")
    assert lookups == ["calm-river-demo.trycloudflare.com"] * 3


def test_start_returns_the_url_and_stop_kills_the_child(monkeypatch):
    fake_binary(monkeypatch, FAKE_CLOUDFLARED)
    quick = Tunnel(8787)

    assert quick.start(timeout=20) == "https://calm-river-demo.trycloudflare.com"
    assert quick.start(timeout=20) == "https://calm-river-demo.trycloudflare.com"
    child = quick._process
    quick.stop()
    quick.stop()

    assert child.wait(timeout=10) is not None
    assert quick.url == ""


def test_start_fails_clearly_when_cloudflared_exits(monkeypatch):
    fake_binary(monkeypatch, "import sys; sys.exit('ERR failed to request quick Tunnel')")
    with pytest.raises(TunnelError, match="cloudflared exited") as failure:
        Tunnel(8787).start(timeout=20)
    assert "failed to request quick Tunnel" in str(failure.value)


def test_start_times_out_without_a_url(monkeypatch):
    fake_binary(monkeypatch, "import time; time.sleep(60)")
    quick = Tunnel(8787)
    with pytest.raises(TunnelError, match="no public URL after 1s"):
        quick.start(timeout=1)
    assert quick._process is None


def test_broken_archive_is_a_tunnel_error_and_leaves_nothing_behind(home, monkeypatch):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"not a tgz"))
    real_client = httpx.Client
    monkeypatch.setattr(tunnel.httpx, "Client", lambda **options: real_client(transport=transport, **options))

    with pytest.raises(TunnelError, match="Could not download"):
        tunnel._download("cloudflared-darwin-arm64.tgz", paths.BIN / "cloudflared")
    assert not any(paths.BIN.iterdir())


def test_binary_that_cannot_run_is_a_tunnel_error(home, monkeypatch):
    monkeypatch.setattr(tunnel, "ensure_binary", lambda: paths.BIN / "missing-cloudflared")
    with pytest.raises(TunnelError, match="Could not run cloudflared"):
        Tunnel(8787).start(timeout=5)
