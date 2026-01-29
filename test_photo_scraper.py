"""
Test scraper to debug photo extraction from Google Maps.
Runs the same logic as the real scraper but with verbose output and visible browser.

Usage:
    python test_photo_scraper.py "https://www.google.com/maps/place/..."
"""

import asyncio
import re
import sys
import ssl
import urllib.request
from pathlib import Path
from datetime import datetime


async def test_photo_scraper(maps_url: str):
    """Test photo scraping with verbose output."""
    from playwright.async_api import async_playwright

    # Create output directory
    output_dir = Path("logs/test_photos") / datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*60}")
    print("PHOTO SCRAPER TEST")
    print(f"{'='*60}")
    print(f"URL: {maps_url}")
    print(f"Output: {output_dir}")
    print(f"{'='*60}\n")

    # Normalize URL to English
    if 'hl=' in maps_url:
        maps_url = re.sub(r'hl=[a-z]{2,3}(-[A-Z]{2})?', 'hl=en', maps_url)
    elif '?' in maps_url:
        maps_url = maps_url + '&hl=en'
    else:
        maps_url = maps_url + '?hl=en'

    print(f"[1] Launching browser (VISIBLE for debugging)...")

    playwright = await async_playwright().start()
    browser = await playwright.chromium.launch(
        headless=False,  # VISIBLE browser for debugging
        args=[
            '--disable-gpu',
            '--disable-software-rasterizer',
            '--disable-dev-shm-usage',
            '--no-first-run',
            '--no-default-browser-check',
            '--window-size=1920,1080',
        ]
    )

    context = await browser.new_context(
        viewport={'width': 1920, 'height': 1080},
        locale='en-US',
        timezone_id='America/New_York'
    )
    page = await context.new_page()

    try:
        print(f"[2] Navigating to Google Maps...")
        await page.goto(maps_url)
        await page.wait_for_selector('h1', timeout=15000)

        # Get business name
        h1 = await page.query_selector('h1')
        business_name = await h1.inner_text() if h1 else "Unknown"
        print(f"[3] Business: {business_name}")

        await asyncio.sleep(2)

        # Look for photo preview section
        print(f"\n[4] Looking for photos section...")
        photo_preview = await page.query_selector('.aoRNLd')

        if not photo_preview:
            print("    ERROR: Could not find photo preview element (.aoRNLd)")
            print("    Taking screenshot of current state...")
            await page.screenshot(path=str(output_dir / "no_photo_section.png"))
            return

        print("    Found photo preview, clicking to open gallery...")
        await photo_preview.click()
        await asyncio.sleep(3)

        # Take screenshot of gallery
        await page.screenshot(path=str(output_dir / "gallery_opened.png"))
        print(f"    Screenshot saved: gallery_opened.png")

        # Find sidebar for scrolling
        sidebar = await page.query_selector('div.m6QErb.DxyBCb')

        seen_base_urls = set()
        first_skipped = False
        all_photos = []
        scroll_num = 0
        max_scrolls = 15
        no_new_count = 0

        print(f"\n[5] Scrolling to collect photos (max {max_scrolls} scrolls)...")
        print(f"    Target: 12 photos (will download every other one)")

        target = 12
        while len(all_photos) < target and scroll_num < max_scrolls:
            scroll_num += 1
            photos_before = len(all_photos)

            if sidebar:
                await sidebar.evaluate('el => el.scrollTop += 600')
            else:
                await page.evaluate('window.scrollBy(0, 600)')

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

                # Skip first image (usually logo)
                if not first_skipped:
                    first_skipped = True
                    seen_base_urls.add(base_url)
                    print(f"    Scroll {scroll_num}: SKIPPED first image (likely logo)")
                    continue

                seen_base_urls.add(base_url)
                all_photos.append(src)

            photos_found = len(all_photos) - photos_before
            print(f"    Scroll {scroll_num}: Found {photos_found} new photos (total: {len(all_photos)})")

            if photos_found == 0:
                no_new_count += 1
                if no_new_count >= 3:
                    print(f"    Stopping: No new photos for 3 scrolls")
                    break
            else:
                no_new_count = 0

        # Take screenshot after scrolling
        await page.screenshot(path=str(output_dir / "after_scrolling.png"))

        print(f"\n[6] Collected {len(all_photos)} total photo URLs")

        # Select every other photo
        photos_to_download = [p for i, p in enumerate(all_photos) if i % 2 == 0][:6]
        print(f"    Selected {len(photos_to_download)} photos to download (every other)")

        # Save all URLs to a text file for inspection
        urls_file = output_dir / "all_photo_urls.txt"
        with open(urls_file, 'w') as f:
            f.write(f"Business: {business_name}\n")
            f.write(f"URL: {maps_url}\n")
            f.write(f"Total photos found: {len(all_photos)}\n")
            f.write(f"Photos to download: {len(photos_to_download)}\n\n")
            f.write("="*60 + "\n")
            f.write("ALL PHOTO URLS:\n")
            f.write("="*60 + "\n\n")
            for i, url in enumerate(all_photos):
                marker = " [SELECTED]" if i % 2 == 0 and i // 2 < 6 else ""
                f.write(f"{i+1}. {url}{marker}\n\n")
        print(f"    Saved all URLs to: all_photo_urls.txt")

        # Download photos
        print(f"\n[7] Downloading photos (converting to high-res URLs)...")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        downloaded = 0
        for i, src in enumerate(photos_to_download):
            filepath = output_dir / f"photo_{i + 1}.jpg"
            try:
                # Convert thumbnail URL to high-res by replacing size params with =w1200
                high_res_url = re.sub(r'=w\d+-h\d+-k-no$', '=w1200', src)
                high_res_url = re.sub(r'=s\d+-k-no$', '=w1200', high_res_url)
                print(f"    Original: ...{src[-30:]}")
                print(f"    High-res: ...{high_res_url[-30:]}")
                with urllib.request.urlopen(high_res_url, context=ctx, timeout=10) as response:
                    data = response.read()
                    filepath.write_bytes(data)
                    size_kb = len(data) / 1024
                    print(f"    photo_{i + 1}.jpg - {size_kb:.1f} KB")
                    downloaded += 1
            except Exception as e:
                print(f"    photo_{i + 1}.jpg - FAILED: {e}")

        print(f"\n{'='*60}")
        print(f"COMPLETE")
        print(f"{'='*60}")
        print(f"Photos downloaded: {downloaded}/{len(photos_to_download)}")
        print(f"Output directory: {output_dir}")
        print(f"\nOpen the directory to inspect the photos!")
        print(f"{'='*60}\n")

    except Exception as e:
        print(f"\nERROR: {e}")
        import traceback
        traceback.print_exc()
        await page.screenshot(path=str(output_dir / "error_state.png"))

    finally:
        print("\n[8] Closing browser...")
        await browser.close()
        await playwright.stop()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python test_photo_scraper.py <google_maps_url>")
        print("\nExample:")
        print('  python test_photo_scraper.py "https://www.google.com/maps/place/..."')
        sys.exit(1)

    url = sys.argv[1]
    asyncio.run(test_photo_scraper(url))
