"""Test script for debugging Google Maps scraper with VISIBLE browser window.

Optimized version with timing for each step to identify inefficiencies.
"""

import asyncio
import re
import time
from pathlib import Path
from datetime import datetime
from playwright.async_api import async_playwright

# Test with a sample business - you can change this URL
TEST_URL = "https://www.google.com/maps/place/Elite+Plumbing,+Heating+%26+Air+Conditioning/@34.1697685,-118.3954687,17z"

# Debug output directory
DEBUG_DIR = Path(__file__).parent / "debug_dumps"
DEBUG_DIR.mkdir(exist_ok=True)

# Timing tracker
TIMINGS = {}


def timed_step(step_name):
    """Decorator/context manager to time steps."""
    class Timer:
        def __init__(self):
            self.start = None
        def __enter__(self):
            self.start = time.time()
            return self
        def __exit__(self, *args):
            elapsed = time.time() - self.start
            TIMINGS[step_name] = elapsed
            print(f"    ⏱ {elapsed:.2f}s")
    return Timer()


async def save_debug(page, step_name: str, is_error: bool = False):
    """Save HTML and screenshot for debugging (only on errors by default)."""
    timestamp = datetime.now().strftime("%H%M%S")
    prefix = "ERROR_" if is_error else ""
    base_name = f"{prefix}{timestamp}_{step_name}"

    try:
        html = await page.content()
        html_path = DEBUG_DIR / f"{base_name}.html"
        html_path.write_text(html, encoding='utf-8')

        screenshot_path = DEBUG_DIR / f"{base_name}.png"
        await page.screenshot(path=str(screenshot_path))
        print(f"    [DEBUG] Saved: {base_name}.html/.png")
    except Exception as e:
        print(f"    [DEBUG] Failed to save: {e}")


async def test_scraper_visible():
    """Run scraper with browser visible on screen for debugging."""
    total_start = time.time()

    print("=" * 60)
    print("OPTIMIZED SCRAPER TEST - Timing each step")
    print("=" * 60)

    playwright = await async_playwright().start()

    browser = await playwright.chromium.launch(
        headless=False,
        args=[
            '--disable-gpu',
            '--disable-software-rasterizer',
            '--disable-dev-shm-usage',
            '--no-first-run',
            '--no-default-browser-check',
        ]
    )

    page = await browser.new_page(viewport={'width': 1280, 'height': 900})
    page.set_default_timeout(15000)  # Reduced from 30s

    # Normalize URL to English
    url = TEST_URL
    if 'hl=' in url:
        url = re.sub(r'hl=[a-z]{2,3}(-[A-Z]{2})?', 'hl=en', url)
    elif '?' in url:
        url = url + '&hl=en'
    else:
        url = url + '?hl=en'

    # =========================================================================
    # STEP 1: Initial page load
    # =========================================================================
    print(f"\n[1] Loading page...")
    with timed_step("1_page_load"):
        try:
            await page.goto(url)
            # Wait for the business name to appear
            await page.wait_for_selector('h1', timeout=10000)
            # Give the page time to fully render all content
            await asyncio.sleep(2)
        except Exception as e:
            print(f"    ERROR: {e}")
            await save_debug(page, "01_load", is_error=True)

    # =========================================================================
    # STEP 2: Cookie consent (quick check)
    # =========================================================================
    print("\n[2] Cookie consent check...")
    with timed_step("2_consent"):
        try:
            # Quick check - don't wait long
            consent = page.locator('button:has-text("Accept all"), button:has-text("Reject all")').first
            if await consent.is_visible(timeout=500):
                await consent.click()
                await asyncio.sleep(0.5)
                print("    Clicked consent")
            else:
                print("    No consent popup")
        except:
            print("    No consent popup")

    # =========================================================================
    # STEP 3: Expand hours + refresh (required for full hours data)
    # =========================================================================
    print("\n[3] Expanding hours and refreshing...")
    with timed_step("3_hours_refresh"):
        try:
            # Click to expand hours BEFORE refresh (matches real scraper)
            expand = await page.query_selector('.OMl5r[aria-expanded="false"]')
            if expand:
                await expand.click()
                await asyncio.sleep(1)
                print("    Expanded hours, now refreshing...")

            # Refresh the page - Google Maps needs this to load full hours data
            await page.reload()
            # Wait for page content instead of networkidle (which always times out)
            await page.wait_for_selector('h1', timeout=10000)
            await asyncio.sleep(1)
            print("    Page refreshed")
        except Exception as e:
            print(f"    ERROR: {e}")

    # =========================================================================
    # STEP 4: Extract hours
    # =========================================================================
    print("\n[4] Extracting hours...")
    with timed_step("4_hours"):
        hours = {}
        try:
            # Click expand again if needed (after refresh)
            expand = await page.query_selector('.OMl5r[aria-expanded="false"]')
            if expand:
                await expand.click()
                await asyncio.sleep(2)

            # Wait for hours table
            await page.wait_for_selector('tr.y0skZc', timeout=5000)

            rows = await page.query_selector_all('tr.y0skZc')
            for row in rows:
                cells = await row.query_selector_all('td')
                if len(cells) >= 2:
                    day_elem = await cells[0].query_selector('div')
                    day = await day_elem.inner_text() if day_elem else await cells[0].inner_text()
                    day = day.strip().split('\n')[0]

                    time_label = await cells[1].get_attribute('aria-label')
                    time_range = time_label.split(',')[0].strip() if time_label else await cells[1].inner_text()

                    if day and time_range:
                        hours[day] = time_range

            print(f"    Found {len(hours)} days")
        except Exception as e:
            print(f"    ERROR: {e}")
            await save_debug(page, "04_hours", is_error=True)

    # =========================================================================
    # STEP 5: Extract website
    # =========================================================================
    print("\n[5] Extracting website...")
    with timed_step("5_website"):
        website = None
        try:
            website_elem = await page.query_selector('[data-item-id="authority"] a')
            if website_elem:
                website = await website_elem.get_attribute('href')
                print(f"    {website}")
            else:
                print("    No website found")
        except Exception as e:
            print(f"    ERROR: {e}")

    # =========================================================================
    # STEP 6: Extract categories
    # =========================================================================
    print("\n[6] Extracting categories...")
    with timed_step("6_categories"):
        categories = []
        try:
            cat_btn = await page.query_selector('button[jsaction*="category"]')
            if cat_btn:
                text = await cat_btn.inner_text()
                categories = [text.strip()]
                print(f"    {categories}")
            else:
                print("    No categories found")
        except Exception as e:
            print(f"    ERROR: {e}")

    # =========================================================================
    # STEP 7: Extract description (scroll down to find it)
    # =========================================================================
    print("\n[7] Extracting description...")
    description = None
    with timed_step("7_description"):
        try:
            # Scroll sidebar to reveal description if needed
            sidebar = await page.query_selector('div.m6QErb.DxyBCb')
            if sidebar:
                await sidebar.evaluate('el => el.scrollTop += 300')
                await asyncio.sleep(0.5)

            desc_selectors = [
                '[data-item-id="merchant-description"]',
                '.PYvSYb',
                'div[aria-label*="About"] span',
                '.WeS02d.fontBodyMedium',
            ]
            for selector in desc_selectors:
                elem = await page.query_selector(selector)
                if elem:
                    text = await elem.inner_text()
                    if text and len(text) > 10:
                        description = text.strip()[:500]
                        print(f"    Found: {description[:60]}...")
                        break
            if not description:
                print("    No description found (some businesses don't have one)")
        except Exception as e:
            print(f"    ERROR: {e}")

    # =========================================================================
    # STEP 8: Photos - two-pass approach (every-other, then sequential if needed)
    # =========================================================================
    print("\n[8] Collecting photos...")
    photo_urls = []
    with timed_step("8_photos"):
        async def collect_photos(every_other: bool) -> list:
            """Collect photos from current page state."""
            photo_preview = await page.query_selector('.aoRNLd')
            if not photo_preview:
                return []

            await photo_preview.click()
            await asyncio.sleep(3)

            sidebar = await page.query_selector('div.m6QErb.DxyBCb')
            seen_bases = set()
            first_skipped = False
            all_photos = []
            scroll_num = 0
            max_scrolls = 15
            no_new_count = 0

            # Keep scrolling until we have enough
            target = 12 if every_other else 6
            while len(all_photos) < target and scroll_num < max_scrolls:
                scroll_num += 1
                photos_before = len(all_photos)

                if sidebar:
                    await sidebar.evaluate('el => el.scrollTop += 600')
                else:
                    await page.evaluate('window.scrollBy(0, 600)')

                await asyncio.sleep(1)

                divs = await page.query_selector_all('div[style*="background-image"]')
                for div in divs:
                    style = await div.get_attribute('style') or ""
                    match = re.search(r'url\(["\']?(https://[^"\']+googleusercontent[^"\']+)["\']?\)', style)
                    if not match:
                        continue

                    photo_url = match.group(1)
                    box = await div.bounding_box()
                    if not box or box['width'] < 200:
                        continue

                    viewport = page.viewport_size
                    if box['y'] < 0 or box['y'] > viewport['height']:
                        continue

                    base = re.sub(r'=w\d+.*$', '', photo_url)
                    base = re.sub(r'=s\d+.*$', '', base)
                    if base in seen_bases:
                        continue

                    # Always skip first image (logo)
                    if not first_skipped:
                        first_skipped = True
                        seen_bases.add(base)
                        continue

                    seen_bases.add(base)
                    all_photos.append(photo_url)

                photos_found = len(all_photos) - photos_before
                if every_other:
                    selected = len([p for i, p in enumerate(all_photos) if i % 2 == 0][:6])
                else:
                    selected = min(len(all_photos), 6)
                print(f"    Scroll {scroll_num}: +{photos_found}, {selected}/6 selected")

                if photos_found == 0:
                    no_new_count += 1
                    if no_new_count >= 3:
                        break
                else:
                    no_new_count = 0

            # Select photos
            if every_other:
                return [p for i, p in enumerate(all_photos) if i % 2 == 0][:6]
            else:
                return all_photos[:6]

        try:
            # First pass: every-other method for variety
            print("    Pass 1: every-other method...")
            photo_urls = await collect_photos(every_other=True)

            # If we didn't get 6, reload and try sequential
            if len(photo_urls) < 6:
                print(f"    Only got {len(photo_urls)}/6, reloading for sequential pass...")
                await page.goto(url)
                await page.wait_for_selector('h1', timeout=10000)
                await asyncio.sleep(1)

                print("    Pass 2: sequential method...")
                photo_urls = await collect_photos(every_other=False)

            print(f"    Final: {len(photo_urls)}/6 photos collected")

        except Exception as e:
            print(f"    ERROR: {e}")
            await save_debug(page, "08_photos", is_error=True)

    # =========================================================================
    # STEP 9: Reload page for reviews (back button unreliable)
    # =========================================================================
    print("\n[9] Reloading page for reviews...")
    with timed_step("9_reload"):
        try:
            await page.goto(url)
            # Wait for the reviews tab to be visible
            await page.wait_for_selector('button[role="tab"]:has-text("Reviews")', timeout=10000)
            print("    Page reloaded, Reviews tab visible")
        except Exception as e:
            print(f"    ERROR: {e}")
            await save_debug(page, "09_reload", is_error=True)

    # =========================================================================
    # STEP 10: Click Reviews tab
    # =========================================================================
    print("\n[10] Opening reviews tab...")
    with timed_step("10_reviews_tab"):
        try:
            reviews_tab = page.locator('button[role="tab"]:has-text("Reviews")').first
            await reviews_tab.click(timeout=3000)
            # Wait for reviews to load
            await page.wait_for_selector('div[data-review-id], div.jftiEf', timeout=5000)
            print("    Reviews tab opened")
        except Exception as e:
            print(f"    ERROR: {e}")
            await save_debug(page, "10_reviews_tab", is_error=True)

    # =========================================================================
    # STEP 11: Sort by highest rating
    # =========================================================================
    print("\n[11] Sorting reviews...")
    with timed_step("11_sort"):
        try:
            sort_btn = page.locator('button[aria-label*="Sort"], button:has-text("Sort")').first
            if await sort_btn.is_visible(timeout=2000):
                await sort_btn.click()
                await asyncio.sleep(0.2)
                await page.keyboard.press('ArrowDown')
                await page.keyboard.press('ArrowDown')
                await page.keyboard.press('Enter')
                await asyncio.sleep(0.5)  # Brief wait for sort to apply
                print("    Sorted by highest rating")
            else:
                print("    Sort button not found")
        except Exception as e:
            print(f"    ERROR: {e}")

    # =========================================================================
    # STEP 12: Extract reviews (matching real scraper - scroll 10x, expand More)
    # =========================================================================
    print("\n[12] Extracting reviews...")
    with timed_step("12_reviews"):
        all_reviews = []
        reviews = []
        try:
            reviews_panel = page.locator('div.m6QErb.DxyBCb.kA9KIf.dS8AEf').first
            seen_texts = set()
            scroll_attempts = 0
            max_scroll_attempts = 10  # Match real scraper

            while len(all_reviews) < 20 and scroll_attempts < max_scroll_attempts:
                containers = page.locator('div[data-review-id], div.jftiEf')
                count = await containers.count()

                for i in range(count):
                    if len(all_reviews) >= 20:
                        break

                    review = containers.nth(i)
                    try:
                        # Get rating
                        rating_elem = review.locator('span[role="img"][aria-label*="star"]')
                        aria = await rating_elem.get_attribute('aria-label', timeout=1000)
                        if not aria:
                            continue
                        match = re.search(r'(\d+)', aria)
                        rating = int(match.group(1)) if match else 0

                        if rating < 4:
                            continue

                        # Scroll into view (matches real scraper)
                        await review.scroll_into_view_if_needed()

                        # Try to expand "More" button (matches real scraper)
                        try:
                            more_btn = review.locator('button.w8nwRe').first
                            if await more_btn.is_visible(timeout=100):
                                await more_btn.click()
                                await asyncio.sleep(0.15)
                        except:
                            pass

                        # Get text
                        text_elem = review.locator('span.wiI7pd, div.MyEned span').first
                        text = await text_elem.text_content(timeout=500) or ''
                        text = text.strip()

                        # Skip duplicates
                        text_key = text[:100]
                        if not text or text_key in seen_texts:
                            continue
                        seen_texts.add(text_key)

                        # Get reviewer name
                        name = "Customer"
                        try:
                            name_elem = review.locator('div.d4r55, button[data-review-id] > div').first
                            name = await name_elem.text_content(timeout=300) or "Customer"
                            name = name.strip()
                        except:
                            pass

                        all_reviews.append({'name': name, 'rating': rating, 'text': text})
                    except:
                        continue

                # Scroll to load more reviews
                if len(all_reviews) < 20:
                    try:
                        await reviews_panel.evaluate('el => el.scrollTop = el.scrollHeight')
                        await asyncio.sleep(0.8)
                    except:
                        pass
                    scroll_attempts += 1

            # Sort: 5-star first, then shortest text (matches real scraper)
            all_reviews.sort(key=lambda x: (-x['rating'], len(x['text'])))

            # Keep top 3 shortest high-rated
            reviews = all_reviews[:3]

            print(f"    Collected {len(all_reviews)} high-rated, keeping best 3:")
            for r in reviews:
                print(f"      {r['name']}: {r['rating']}★ - {r['text'][:50]}...")
        except Exception as e:
            print(f"    ERROR: {e}")
            await save_debug(page, "12_reviews", is_error=True)

    # =========================================================================
    # COMPUTE is_24_7
    # =========================================================================
    is_24_7 = False
    if hours and len(hours) >= 7:
        indicators = ["open 24 hours", "24 hours", "24 hrs", "24hr",
                      "12:00 am – 12:00 am", "00:00 – 00:00"]
        all_24 = all(
            any(ind in time_val.lower() for ind in indicators)
            for time_val in hours.values()
        )
        is_24_7 = all_24

    # =========================================================================
    # RESULTS SUMMARY
    # =========================================================================
    total_time = time.time() - total_start

    print("\n" + "=" * 60)
    print("DATA COLLECTED")
    print("=" * 60)

    print(f"\n  Hours: {len(hours)} days")
    if hours:
        for day, time_range in hours.items():
            print(f"    {day}: {time_range}")

    print(f"\n  is_24_7: {is_24_7}")

    print(f"\n  Description: {description[:80] + '...' if description else 'NOT FOUND'}")

    print(f"\n  Website: {website or 'NOT FOUND'}")

    print(f"\n  Categories: {categories or 'NOT FOUND'}")

    print(f"\n  Photos: {len(photo_urls)} URLs")
    for i, p in enumerate(photo_urls[:3]):
        print(f"    {i+1}. {p[:60]}...")

    print(f"\n  Reviews: {len(all_reviews)} collected, {len(reviews)} kept")
    for r in reviews:
        print(f"    {r['name']}: {r['rating']}★ - {r['text'][:50]}...")

    print("\n" + "=" * 60)
    print("TIMING SUMMARY")
    print("=" * 60)

    for step, elapsed in TIMINGS.items():
        bar = "█" * int(elapsed * 5)
        print(f"  {step:20s} {elapsed:5.2f}s {bar}")

    print(f"\n  {'TOTAL':20s} {total_time:5.2f}s")

    # Quick pass/fail check
    print("\n" + "=" * 60)
    print("PASS/FAIL CHECK")
    print("=" * 60)
    checks = [
        ("Hours", len(hours) >= 7, f"{len(hours)}/7 days"),
        ("Description", description is not None, f"{len(description) if description else 0} chars"),
        ("Photos", len(photo_urls) >= 3, f"{len(photo_urls)} found"),
        ("Reviews", len(all_reviews) >= 1, f"{len(all_reviews)} found, kept {len(reviews)}"),
    ]
    all_passed = all(passed for _, passed, _ in checks)
    for check_name, passed, count in checks:
        status = "✓" if passed else "✗"
        print(f"  {status} {check_name:12} ({count})")

    print(f"\n  {'ALL PASSED' if all_passed else 'SOME FAILED'}")
    print("=" * 60)

    input("\nPress Enter to close browser...")

    await browser.close()
    await playwright.stop()


if __name__ == "__main__":
    print("\nOptimized scraper test with timing.")
    print("-" * 60)

    custom_url = input(f"Enter Google Maps URL (or press Enter for default):\n")
    if custom_url.strip():
        TEST_URL = custom_url.strip()

    print(f"\nUsing URL: {TEST_URL}\n")

    asyncio.run(test_scraper_visible())
