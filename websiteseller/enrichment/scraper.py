"""Google Maps scraper for lead enrichment."""

import asyncio
import re
from pathlib import Path
from typing import Optional, List, Dict, Any
from dataclasses import dataclass, field
import hashlib
import urllib.request
import ssl


@dataclass
class EnrichmentResult:
    """Result of scraping a Google Maps page."""
    lead_id: int
    success: bool = False
    hours: Optional[Dict[str, str]] = None
    description: Optional[str] = None
    categories: List[str] = field(default_factory=list)
    photo_urls: List[str] = field(default_factory=list)
    website: Optional[str] = None
    error: Optional[str] = None


class GoogleMapsScraper:
    """Scrape business details from Google Maps."""

    def __init__(self, photos_dir: Path, business_type: str):
        self.photos_dir = photos_dir / business_type
        self.photos_dir.mkdir(parents=True, exist_ok=True)
        self._playwright = None
        self._browser = None

    async def _get_browser(self):
        """Get or create browser instance."""
        if self._browser is None:
            from playwright.async_api import async_playwright
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=False,
                args=[
                    '--disable-gpu',
                    '--disable-software-rasterizer',
                    '--disable-dev-shm-usage',
                    '--no-first-run',
                    '--no-default-browser-check',
                    '--disable-backgrounding-occluded-windows',
                    '--disable-renderer-backgrounding',
                    '--window-position=-32000,-32000',
                    '--window-size=800,600',
                    '--start-minimized',
                    '--no-focus-on-navigate',
                    '--disable-focus-on-load',
                ]
            )
        return self._browser

    async def close(self):
        """Close browser and playwright."""
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None

    def _normalize_maps_url(self, url: str) -> str:
        """Normalize Google Maps URL to use English language."""
        # Replace any hl= parameter with hl=en, or add it if missing
        if 'hl=' in url:
            url = re.sub(r'hl=[a-z]{2,3}(-[A-Z]{2})?', 'hl=en', url)
        elif '?' in url:
            url = url + '&hl=en'
        else:
            url = url + '?hl=en'
        return url

    async def scrape_business(self, maps_url: str, lead_id: int) -> EnrichmentResult:
        """Scrape business details from Google Maps URL."""
        result = EnrichmentResult(lead_id=lead_id)

        # Force English language
        maps_url = self._normalize_maps_url(maps_url)

        try:
            browser = await self._get_browser()
            page = await browser.new_page()
            page.set_default_timeout(30000)

            await page.goto(maps_url)
            await page.wait_for_load_state('networkidle', timeout=15000)
            await asyncio.sleep(1)

            # Click to expand hours before refresh (required for full hours data)
            expand = await page.query_selector('.OMl5r[aria-expanded="false"]')
            if expand:
                await expand.click()
                await asyncio.sleep(1)

            # Refresh the page - Google Maps needs this to load full hours data
            await page.reload()
            await page.wait_for_load_state('networkidle', timeout=15000)
            await asyncio.sleep(2)

            # Extract all data
            result.hours = await self._extract_hours(page)
            result.description = await self._extract_description(page)
            result.categories = await self._extract_categories(page)
            result.photo_urls = await self._extract_photo_urls(page)
            result.website = await self._extract_website(page)

            result.success = True
            await page.close()

        except Exception as e:
            result.error = str(e)

        return result

    async def _extract_hours(self, page) -> Optional[Dict[str, str]]:
        """Extract business hours for all days of the week."""
        try:
            # Click to expand hours if collapsed
            expand = await page.query_selector('.OMl5r[aria-expanded="false"]')
            if expand:
                await expand.click()
                await asyncio.sleep(2)

            # Get all hour rows
            rows = await page.query_selector_all('tr.y0skZc')

            hours = {}
            for row in rows:
                cells = await row.query_selector_all('td')
                if len(cells) >= 2:
                    day_elem = await cells[0].query_selector('div')
                    day = await day_elem.inner_text() if day_elem else await cells[0].inner_text()
                    day = day.strip().split('\n')[0]

                    time_label = await cells[1].get_attribute('aria-label')
                    if time_label:
                        time_range = time_label.split(',')[0].strip()
                    else:
                        time_range = await cells[1].inner_text()
                        time_range = time_range.strip()

                    if day and time_range:
                        hours[day] = time_range

            if hours:
                return hours

            # Fallback: try to get summary text if table extraction failed
            summary_selectors = ['.o0Svhf span', '[data-item-id="oh"] .fontBodyMedium span']
            for selector in summary_selectors:
                elements = await page.query_selector_all(selector)
                for elem in elements:
                    text = await elem.inner_text()
                    text = text.strip()
                    if text and ('hour' in text.lower() or 'open' in text.lower() or 'close' in text.lower()):
                        return {"Hours": text}

        except:
            pass

        return None

    async def _extract_description(self, page) -> Optional[str]:
        """Extract business description."""
        try:
            selectors = [
                '[data-item-id="merchant-description"]',
                '.PYvSYb',
                '[aria-label*="About"]',
            ]
            for selector in selectors:
                element = await page.query_selector(selector)
                if element:
                    text = await element.inner_text()
                    if text and len(text) > 10:
                        return text.strip()[:500]
        except:
            pass
        return None

    async def _extract_categories(self, page) -> List[str]:
        """Extract business categories."""
        try:
            category_elem = await page.query_selector('button[jsaction*="category"]')
            if category_elem:
                text = await category_elem.inner_text()
                return [text.strip()]

            buttons = await page.query_selector_all('.DkEaL')
            categories = []
            for btn in buttons[:3]:
                text = await btn.inner_text()
                if text:
                    categories.append(text.strip())
            return categories
        except:
            pass
        return []

    async def _extract_photo_urls(self, page) -> List[str]:
        """Extract photo URLs from the page."""
        photo_urls = []

        try:
            # Try to click photos button
            photos_selectors = [
                'button[aria-label*="Photo"]',
                'button[aria-label*="photo"]',
                '[data-item-id="photos"]',
                'a[href*="/photos"]',
                '[aria-label*="All photos"]',
            ]

            for selector in photos_selectors:
                photos_btn = await page.query_selector(selector)
                if photos_btn:
                    try:
                        await photos_btn.click()
                        await asyncio.sleep(2)
                        break
                    except:
                        continue

            # Try multiple image selectors
            image_selectors = [
                'img[src*="googleusercontent"]',
                'img[src*="gstatic"]',
                'img[src*="ggpht"]',
                'img[data-src*="googleusercontent"]',
                '.aoRNLd img',
                '[data-photo-index] img',
            ]

            seen_urls = set()
            for selector in image_selectors:
                images = await page.query_selector_all(selector)

                for img in images:
                    src = await img.get_attribute('src') or await img.get_attribute('data-src')
                    if not src:
                        continue

                    # Skip tiny images
                    if '=s32' in src or '=s64' in src or '=s26' in src:
                        continue

                    # Only Google image CDN URLs
                    if not any(cdn in src for cdn in ['googleusercontent', 'gstatic', 'ggpht']):
                        continue

                    # Get higher resolution version
                    high_res = re.sub(r'=w\d+-h\d+', '=w800-h600', src)
                    high_res = re.sub(r'=s\d+', '=s800', high_res)

                    if high_res not in seen_urls:
                        seen_urls.add(high_res)
                        photo_urls.append(high_res)

                    if len(photo_urls) >= 6:
                        break

                if len(photo_urls) >= 6:
                    break

        except:
            pass

        return photo_urls

    async def _extract_website(self, page) -> Optional[str]:
        """Extract business website URL."""
        try:
            website_elem = await page.query_selector('[data-item-id="authority"]')
            if website_elem:
                link = await website_elem.query_selector('a')
                if link:
                    return await link.get_attribute('href')
        except:
            pass
        return None

    def download_photo(self, url: str, lead_id: int, index: int) -> Optional[str]:
        """Download a photo and return local path."""
        try:
            lead_dir = self.photos_dir / str(lead_id)
            lead_dir.mkdir(exist_ok=True)

            url_hash = hashlib.md5(url.encode()).hexdigest()[:8]
            filename = f"photo_{index}_{url_hash}.jpg"
            filepath = lead_dir / filename

            if filepath.exists():
                return str(filepath)

            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE

            with urllib.request.urlopen(url, context=ctx, timeout=10) as response:
                filepath.write_bytes(response.read())

            return str(filepath)
        except:
            return None


def scrape_lead_sync(maps_url: str, lead_id: int, photos_dir: Path, business_type: str) -> EnrichmentResult:
    """Synchronous wrapper for scraping a lead."""
    scraper = GoogleMapsScraper(photos_dir, business_type)

    async def run():
        try:
            result = await scraper.scrape_business(maps_url, lead_id)
            return result
        finally:
            await scraper.close()

    try:
        return asyncio.run(run())
    except Exception as e:
        return EnrichmentResult(lead_id=lead_id, success=False, error=str(e))
