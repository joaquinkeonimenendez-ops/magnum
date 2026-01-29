"""Google Maps scraper for lead enrichment."""

import asyncio
import logging
import re
from pathlib import Path
from typing import Optional, List, Dict, Any
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import urllib.request
import ssl
import threading
import time

# Setup file logger for scraper errors
_scraper_logger = None

def _get_scraper_logger():
    """Get or create the scraper error logger."""
    global _scraper_logger
    if _scraper_logger is None:
        _scraper_logger = logging.getLogger('scraper_errors')
        _scraper_logger.setLevel(logging.DEBUG)
        _scraper_logger.propagate = False

        log_dir = Path(__file__).parent.parent.parent / 'logs'
        log_dir.mkdir(exist_ok=True)

        log_file = log_dir / 'scraper_errors.log'
        handler = logging.FileHandler(log_file, encoding='utf-8')
        handler.setLevel(logging.DEBUG)
        formatter = logging.Formatter(
            '%(asctime)s | %(levelname)s | %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        handler.setFormatter(formatter)
        _scraper_logger.addHandler(handler)
    return _scraper_logger


@dataclass
class Review:
    """A single review from Google Maps."""
    name: str
    rating: int
    text: str


def is_24_7(hours: Optional[Dict[str, str]]) -> bool:
    """
    Determine if a business operates 24/7 based on scraped hours data.

    Args:
        hours: Dictionary mapping day names to time ranges, e.g.:
               {"Monday": "Open 24 hours", "Tuesday": "Open 24 hours", ...}

    Returns:
        True if the business appears to be open 24/7, False otherwise.
    """
    if not hours:
        return False

    # Common indicators of 24-hour operation in Google Maps
    twenty_four_hour_indicators = [
        "open 24 hours",
        "24 hours",
        "24 hrs",
        "24hr",
        "12:00 am – 12:00 am",
        "12:00am – 12:00am",
        "12:00 am - 12:00 am",
        "12:00am - 12:00am",
        "00:00 – 00:00",
        "00:00 - 00:00",
        "midnight – midnight",
        "midnight - midnight",
    ]

    # Required days for a business to be considered 24/7
    required_days = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}

    # Normalize and check hours
    found_days = set()
    all_24_hour = True

    for day, time_range in hours.items():
        day_lower = day.lower().strip()
        time_lower = time_range.lower().strip()

        # Track which days we have data for
        for req_day in required_days:
            if req_day in day_lower:
                found_days.add(req_day)
                break

        # Check if this day is 24 hours
        is_24_hour_day = any(indicator in time_lower for indicator in twenty_four_hour_indicators)

        if not is_24_hour_day:
            all_24_hour = False

    # Business is 24/7 if we have all 7 days and they're all 24 hours
    return len(found_days) == 7 and all_24_hour


@dataclass
class EnrichmentResult:
    """Result of scraping a Google Maps page."""
    lead_id: int
    success: bool = False
    hours: Optional[Dict[str, str]] = None
    is_24_7: bool = False
    description: Optional[str] = None
    categories: List[str] = field(default_factory=list)
    photo_urls: List[str] = field(default_factory=list)
    website: Optional[str] = None
    reviews: List[Review] = field(default_factory=list)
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
                    '--window-size=1920,1080',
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
            page = await browser.new_page(viewport={'width': 1920, 'height': 1080})
            page.set_default_timeout(30000)

            # Initial page load - wait for h1 instead of networkidle
            await page.goto(maps_url)
            await page.wait_for_selector('h1', timeout=10000)
            await asyncio.sleep(2)

            # Click to expand hours before refresh (required for full hours data)
            expand = await page.query_selector('.OMl5r[aria-expanded="false"]')
            if expand:
                await expand.click()
                await asyncio.sleep(1)

            # Refresh the page - Google Maps needs this to load full hours data
            await page.reload()
            await page.wait_for_selector('h1', timeout=10000)
            await asyncio.sleep(1)

            # Extract all data
            result.hours = await self._extract_hours(page)
            result.is_24_7 = is_24_7(result.hours)
            result.description = await self._extract_description(page)
            result.categories = await self._extract_categories(page)
            result.website = await self._extract_website(page)  # Must be before photos (photos navigates away)
            result.photo_urls = await self._extract_photo_urls(page, lead_id, maps_url)
            result.reviews = await self._extract_reviews(page, maps_url, lead_id)

            result.success = True
            await page.close()

        except Exception as e:
            result.error = str(e)

        return result

    async def _extract_hours(self, page) -> Optional[Dict[str, str]]:
        """Extract business hours for all days of the week."""
        try:
            # Click to expand hours if collapsed (after refresh)
            expand = await page.query_selector('.OMl5r[aria-expanded="false"]')
            if expand:
                await expand.click()
                await asyncio.sleep(2)

            # Wait for hours table
            await page.wait_for_selector('tr.y0skZc', timeout=5000)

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
            # Scroll sidebar to reveal description if needed
            sidebar = await page.query_selector('div.m6QErb.DxyBCb')
            if sidebar:
                await sidebar.evaluate('el => el.scrollTop += 300')
                await asyncio.sleep(0.5)

            selectors = [
                '[data-item-id="merchant-description"]',
                '.PYvSYb',
                'div[aria-label*="About"] span',
                '.WeS02d.fontBodyMedium',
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

    async def _extract_photo_urls(self, page, lead_id: int, maps_url: str) -> List[str]:
        """Extract photos using two-pass approach: every-other first, then sequential if needed."""
        photo_paths = []

        try:
            # Create lead's photo directory
            if lead_id:
                lead_dir = self.photos_dir / str(lead_id)
                lead_dir.mkdir(exist_ok=True)
            else:
                lead_dir = self.photos_dir

            # First pass: every-other method for variety
            photo_paths = await self._collect_photos(page, lead_dir, every_other=True)

            # If we didn't get 6, refresh and try sequential method
            if len(photo_paths) < 6:
                await page.goto(maps_url)
                await page.wait_for_selector('h1', timeout=10000)
                await asyncio.sleep(1)
                photo_paths = await self._collect_photos(page, lead_dir, every_other=False)

        except:
            pass

        return photo_paths

    async def _collect_photos(self, page, lead_dir: Path, every_other: bool = True) -> List[str]:
        """Collect photos from the current page state with scroll-until-enough approach."""
        photo_paths = []

        # Click on the photos section
        photo_preview = await page.query_selector('.aoRNLd')
        if not photo_preview:
            return []

        await photo_preview.click()
        await asyncio.sleep(3)

        sidebar = await page.query_selector('div.m6QErb.DxyBCb')
        seen_base_urls = set()
        first_skipped = False
        all_photos = []
        scroll_num = 0
        max_scrolls = 15
        no_new_count = 0

        # Keep scrolling until we have enough photos
        target = 12 if every_other else 6
        while len(all_photos) < target and scroll_num < max_scrolls:
            scroll_num += 1
            photos_before = len(all_photos)

            if sidebar:
                await sidebar.evaluate('el => el.scrollTop += 600')
            else:
                await page.evaluate('window.scrollBy(0, 600)')

            # Wait for high quality images to load
            await asyncio.sleep(1)

            # Find all divs with background-image
            divs_with_bg = await page.query_selector_all('div[style*="background-image"]')

            for div in divs_with_bg:
                style = await div.get_attribute('style') or ""
                match = re.search(r'url\(["\']?(https://[^"\']+googleusercontent[^"\']+)["\']?\)', style)
                if not match:
                    continue

                src = match.group(1)
                box = await div.bounding_box()
                if not box or box['width'] < 200:
                    continue

                # Check if actually visible in viewport
                viewport = page.viewport_size
                if box['y'] < 0 or box['y'] > viewport['height']:
                    continue

                base_url = re.sub(r'=w\d+.*$', '', src)
                base_url = re.sub(r'=s\d+.*$', '', base_url)

                if base_url in seen_base_urls:
                    continue

                # Always skip the first image (logo) - NEVER include it
                if not first_skipped:
                    first_skipped = True
                    seen_base_urls.add(base_url)
                    continue

                seen_base_urls.add(base_url)
                all_photos.append(src)

            # Stop if no new photos found for 3 scrolls in a row
            photos_found = len(all_photos) - photos_before
            if photos_found == 0:
                no_new_count += 1
                if no_new_count >= 3:
                    break
            else:
                no_new_count = 0

        # Select photos based on method
        if every_other:
            photos_to_download = [p for i, p in enumerate(all_photos) if i % 2 == 0][:6]
        else:
            photos_to_download = all_photos[:6]

        # Download photos
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        for i, src in enumerate(photos_to_download):
            filepath = lead_dir / f"photo_{i + 1}.jpg"
            try:
                # Convert thumbnail URL to high-res by replacing size params with =w1200
                high_res_url = re.sub(r'=w\d+-h\d+-k-no$', '=w1200', src)
                high_res_url = re.sub(r'=s\d+-k-no$', '=w1200', high_res_url)
                with urllib.request.urlopen(high_res_url, context=ctx, timeout=10) as response:
                    filepath.write_bytes(response.read())
                photo_paths.append(str(filepath))
            except:
                pass

        return photo_paths

    async def _extract_website(self, page) -> Optional[str]:
        """Extract business website URL."""
        try:
            # Try data-item-id="authority" first
            website_elem = await page.query_selector('[data-item-id="authority"]')
            if website_elem:
                link = await website_elem.query_selector('a')
                if link:
                    return await link.get_attribute('href')

            # Fallback: find first external link on page (not google)
            links = await page.query_selector_all('a[href^="http"]')
            for link in links:
                try:
                    href = await link.get_attribute('href') or ""
                    if 'google' not in href.lower():
                        return href
                except:
                    pass
        except:
            pass
        return None

    async def _extract_reviews(self, page, maps_url: str, lead_id: int = None) -> List[Review]:
        """Extract up to 3 short, high-rated reviews from Google Maps."""
        logger = _get_scraper_logger()
        reviews = []
        log_prefix = f"lead={lead_id}" if lead_id else "lead=?"

        try:
            # Full page reload for reviews (back button is unreliable)
            await page.goto(maps_url)
            await page.wait_for_selector('button[role="tab"]:has-text("Reviews")', timeout=10000)

            # Click on the Reviews tab
            reviews_tab = page.locator('button[role="tab"]:has-text("Reviews")')
            try:
                await reviews_tab.wait_for(state='visible', timeout=5000)
                await reviews_tab.click()
                await page.wait_for_selector('div[data-review-id], div.jftiEf', timeout=5000)
            except Exception as e:
                logger.warning(f"{log_prefix} | Reviews tab not found: {e}")
                return []

            # Click the sort dropdown and select "Highest rating"
            try:
                sort_button = page.locator('button[aria-label*="Sort"], button:has-text("Sort"), button[data-value="Sort"]').first
                await sort_button.wait_for(state='visible', timeout=5000)
                await sort_button.click()
                await asyncio.sleep(0.3)

                # Select "Highest rating" (3rd option - down, down, enter)
                await page.keyboard.press('ArrowDown')
                await page.keyboard.press('ArrowDown')
                await page.keyboard.press('Enter')
                await asyncio.sleep(0.5)
            except Exception as e:
                # Sorting failed, continue without sorting (not critical)
                logger.debug(f"{log_prefix} | Sort failed (continuing): {e}")

            # Find the scrollable reviews panel and scroll to load more
            reviews_panel = page.locator('div.m6QErb.DxyBCb.kA9KIf.dS8AEf').first

            scraped_reviews = []
            seen_texts = set()
            scroll_attempts = 0
            max_scroll_attempts = 10

            while len(scraped_reviews) < 20 and scroll_attempts < max_scroll_attempts:
                review_containers = page.locator('div[data-review-id], div.jftiEf')
                review_count = await review_containers.count()

                for i in range(review_count):
                    if len(scraped_reviews) >= 20:
                        break

                    review = review_containers.nth(i)

                    # Check rating - want 5 stars, fallback to 4 stars
                    rating_num = 0
                    try:
                        rating_element = review.locator('span[role="img"][aria-label*="star"]')
                        aria_label = await rating_element.get_attribute('aria-label', timeout=1000)
                        if aria_label:
                            match = re.search(r'(\d+)', aria_label)
                            if match:
                                rating_num = int(match.group(1))
                    except Exception:
                        continue

                    if rating_num < 4:
                        continue

                    # Scroll into view
                    await review.scroll_into_view_if_needed()

                    # Extract review text
                    review_text = ''
                    try:
                        # Try to expand "More" button
                        try:
                            more_button = review.locator('button.w8nwRe').first
                            if await more_button.is_visible(timeout=100):
                                await more_button.click()
                                await asyncio.sleep(0.15)
                        except Exception:
                            pass

                        text_element = review.locator('span.wiI7pd, div.MyEned span').first
                        review_text = await text_element.text_content(timeout=500) or ''
                    except Exception:
                        continue

                    # Skip empty or duplicate reviews
                    text_key = review_text.strip()[:100]
                    if not text_key or text_key in seen_texts:
                        continue
                    seen_texts.add(text_key)

                    # Extract reviewer name
                    reviewer_name = 'Customer'
                    try:
                        name_element = review.locator('div.d4r55, button[data-review-id] > div').first
                        reviewer_name = await name_element.text_content(timeout=300) or 'Customer'
                    except Exception:
                        pass

                    scraped_reviews.append({
                        'name': reviewer_name.strip(),
                        'rating': rating_num,
                        'text': review_text.strip(),
                    })

                # Scroll to load more reviews
                if len(scraped_reviews) < 20:
                    try:
                        await reviews_panel.evaluate('el => el.scrollTop = el.scrollHeight')
                        await asyncio.sleep(0.8)
                    except Exception:
                        pass
                    scroll_attempts += 1

            # Sort by rating (5 stars first), then by text length (shortest first)
            scraped_reviews.sort(key=lambda x: (-x['rating'], len(x['text'])))

            # Return the 3 shortest high-rated reviews
            for r in scraped_reviews[:3]:
                reviews.append(Review(
                    name=r['name'],
                    rating=r['rating'],
                    text=r['text']
                ))

            # Log if no reviews found despite trying
            if not reviews and review_count > 0:
                logger.warning(f"{log_prefix} | No reviews extracted from {review_count} containers")
            elif not reviews:
                logger.info(f"{log_prefix} | No review containers found on page")

        except Exception as e:
            logger.error(f"{log_prefix} | Review extraction failed: {e}")

        return reviews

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
