"""Chromium for the Google Maps scraper: one-time install, launch, and the page setup both scrapers share."""

from __future__ import annotations

import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from playwright.async_api import Browser, BrowserContext, Page, async_playwright
from playwright.async_api import Error as PlaywrightError

from magnum.ui.console import say

PAGE_TIMEOUT_MS = 20_000

CONSENT_BUTTONS = (
    'button[aria-label="Accept all"]',
    'button:has-text("Accept all")',
    'button:has-text("I agree")',
    'form[action*="consent"] button',
)


class MapsError(Exception):
    """Something the user should read as one line: blocked by Google, no browser, no network."""


async def ensure_chromium() -> None:
    async with async_playwright() as playwright:
        installed = Path(playwright.chromium.executable_path).exists()
    if installed:
        return
    say("Downloading the Chromium browser for the Maps scraper. This happens once (a few hundred MB).")
    process = await asyncio.create_subprocess_exec(sys.executable, "-m", "playwright", "install", "chromium")
    if await process.wait() != 0:
        raise MapsError(f"Chromium install failed. Try it by hand: {sys.executable} -m playwright install chromium")


@asynccontextmanager
async def open_browser(headless: bool = True) -> AsyncIterator[Browser]:
    await ensure_chromium()
    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch(headless=headless)
        except PlaywrightError as error:
            raise MapsError(f"Chromium did not start: {first_line(error)}") from error
        try:
            yield browser
        finally:
            await browser.close()


async def new_context(browser: Browser) -> BrowserContext:
    """English Maps at a desktop size, so the selectors and labels we read are stable."""
    context = await browser.new_context(locale="en-US", viewport={"width": 1366, "height": 900})
    context.set_default_timeout(PAGE_TIMEOUT_MS)
    return context


def first_line(error: PlaywrightError) -> str:
    """Playwright messages carry a call log after the first line."""
    return error.message.strip().splitlines()[0] if error.message.strip() else type(error).__name__


def english(url: str) -> str:
    if "hl=" in url:
        return url
    return url + ("&" if "?" in url else "?") + "hl=en"


async def goto_maps(page: Page, url: str) -> None:
    """Load a Maps URL, click through the EU cookie wall if it shows, and stop if Google blocks us."""
    try:
        await page.goto(english(url), wait_until="domcontentloaded")
    except PlaywrightError as error:
        # "Page.goto: net::ERR_NAME_NOT_RESOLVED at https://..." -> "net::ERR_NAME_NOT_RESOLVED"
        reason = first_line(error).removeprefix("Page.goto: ").split(" at ")[0]
        raise MapsError(f"Could not reach Google Maps ({reason}). Check your connection and try again.") from error
    if "consent.google" in page.url:
        await _accept_cookies(page)
    if "/sorry/" in page.url:
        raise MapsError(
            "Google Maps is asking for a captcha (too many requests from this network). "
            "Wait a while, or run with the bundled sample leads."
        )


async def _accept_cookies(page: Page) -> None:
    for selector in CONSENT_BUTTONS:
        button = page.locator(selector).first
        if await button.count() and await button.is_visible():
            await button.click()
            await page.wait_for_url("**/maps/**")
            return
