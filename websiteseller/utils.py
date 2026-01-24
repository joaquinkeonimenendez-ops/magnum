"""Utility functions."""

import webbrowser


def open_in_browser(url: str) -> None:
    """Open URL in Chrome, falling back to default browser if Chrome not available."""
    try:
        chrome = webbrowser.get('chrome')
        chrome.open(url)
    except webbrowser.Error:
        # Chrome not found, fall back to default
        webbrowser.open(url)
