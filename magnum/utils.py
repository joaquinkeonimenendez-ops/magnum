"""Utility functions."""

import subprocess
import sys
import os


def open_in_browser(url: str) -> None:
    """Open URL in Chrome, falling back to default browser if Chrome not available."""
    if sys.platform == 'win32':
        # Windows: Try common Chrome paths
        chrome_paths = [
            os.path.expandvars(r'%ProgramFiles%\Google\Chrome\Application\chrome.exe'),
            os.path.expandvars(r'%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe'),
            os.path.expandvars(r'%LocalAppData%\Google\Chrome\Application\chrome.exe'),
        ]

        for chrome_path in chrome_paths:
            if os.path.exists(chrome_path):
                subprocess.Popen([chrome_path, url])
                return

        # Chrome not found, fall back to default
        os.startfile(url)

    elif sys.platform == 'darwin':
        # macOS
        subprocess.Popen(['open', '-a', 'Google Chrome', url])

    else:
        # Linux
        try:
            subprocess.Popen(['google-chrome', url])
        except FileNotFoundError:
            import webbrowser
            webbrowser.open(url)
