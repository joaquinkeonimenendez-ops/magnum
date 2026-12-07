"""Terminal output helpers shared by every phase.

The look is a plain scrolling log: worker lines, timestamped stage lines, and a
one-line heartbeat for long waits. No boxes unless a screen really needs one.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from rich.console import Console
from rich.live import Live
from rich.markup import escape
from rich.text import Text

console = Console(highlight=False)

FOUND = "bright_green"
SAVED = "green"
DIM = "bright_black"
LABEL = "bright_cyan"
STAGE = "bright_blue"


def say(message: str = "", style: str | None = None) -> None:
    console.print(escape(message), style=style)


def worker(worker_id: int, message: str, style: str | None = None) -> None:
    """[Worker 3] Opening Maps profile: Bonfe's Plumbing"""
    console.print(f"\\[Worker {worker_id}] {escape(message)}", style=style)


def stage(tag: str, message: str) -> None:
    """[15:25:45] CONFIG         business_type=plumber"""
    now = datetime.now().strftime("%H:%M:%S")
    console.print(f"[{DIM}]\\[{now}][/] [{STAGE}]{tag:<14}[/] {escape(message)}")


def banner(title: str) -> None:
    width = max(42, len(title) + 6)
    edge = "+" + "-" * (width - 2) + "+"
    console.print(edge, style=f"bold {LABEL}")
    console.print("|" + title.center(width - 2) + "|", style=f"bold {LABEL}")
    console.print(edge, style=f"bold {LABEL}")


def field(label: str, value: object) -> None:
    """Business type: plumber"""
    console.print(f"[{LABEL}]{escape(label)}:[/] {escape(str(value))}")


def rule(char: str = "=") -> None:
    console.print(char * min(console.width, 120), style=DIM if char == "-" else None)


def ok(message: str) -> None:
    console.print(f"[bright_green]✓[/] {escape(message)}")


def warn(message: str) -> None:
    console.print(f"[yellow]![/] {escape(message)}")


def fail(message: str) -> None:
    console.print(f"[bright_red]✗[/] {escape(message)}")


def clock(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes:02d}:{secs:02d}"


class Heartbeat:
    """A single line that shows a long step is still alive.

        RESEARCH       Researching existing plumbing websites | ... elapsed=00:04

    Use as a context manager, call update() to change the message.
    """

    def __init__(self, tag: str, message: str):
        self.tag = tag
        self.message = message
        self._start = time.monotonic()
        self._live = Live(get_renderable=self._render, console=console, refresh_per_second=5, transient=True)

    def _render(self) -> Text:
        elapsed = time.monotonic() - self._start
        frame = "|/-\\"[int(elapsed * 5) % 4]
        dots = "." * (int(elapsed * 2) % 3 + 1)
        line = Text()
        line.append(f"{self.tag:<14} ", style=STAGE)
        line.append(f"{self.message} ")
        line.append(frame, style="yellow")
        line.append(f" {dots:<3}", style=LABEL)
        line.append(f" elapsed={clock(elapsed)}")
        return line

    def update(self, message: str) -> None:
        self.message = message

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self._start

    def __enter__(self) -> "Heartbeat":
        # rich keeps one live display per console; a background job must not take over the one on screen
        if threading.current_thread() is threading.main_thread():
            self._live.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._live.stop()
