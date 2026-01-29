"""
Google Maps Business Scraper - Finds businesses without websites
Useful for lead generation to sell web development services
"""

import csv
import time
import random
import re
import threading
import queue
import requests
import signal
import sys
import os
import shutil
import logging
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout


# Debug logging for HTML structure changes
debug_logger = None
debug_logging_active = False
debug_log_lock = threading.Lock()
anomaly_halt_triggered = False
anomaly_halt_lock = threading.Lock()


def setup_debug_logger():
    """Set up file-based debug logger for HTML structure issues"""
    global debug_logger
    if debug_logger is not None:
        return debug_logger

    debug_logger = logging.getLogger("scraper_debug")
    debug_logger.setLevel(logging.DEBUG)

    # Create logs directory if it doesn't exist
    os.makedirs("logs", exist_ok=True)

    # File handler with timestamp in filename
    log_filename = f"logs/scraper_debug_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    file_handler = logging.FileHandler(log_filename, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)

    # Detailed format for debug logs
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
    file_handler.setFormatter(formatter)

    debug_logger.addHandler(file_handler)
    debug_logger.propagate = False  # Don't print to console

    return debug_logger


def activate_debug_logging(worker_id: int, city: str, lead_count: int, total_count: int):
    """Activate debug logging when 100% lead detection is detected"""
    global debug_logging_active

    with debug_log_lock:
        if not debug_logging_active:
            debug_logging_active = True
            logger = setup_debug_logger()
            logger.warning("=" * 80)
            logger.warning("DEBUG LOGGING ACTIVATED - 100% LEAD DETECTION ANOMALY")
            logger.warning(f"Worker {worker_id} in {city}: {lead_count}/{total_count} new listings are leads")
            logger.warning("This may indicate HTML structure changes - logging listing HTML for diagnosis")
            logger.warning("=" * 80)
            print(f"\n[DEBUG] 100% lead detection anomaly! Debug logging activated - check logs/ folder")


def log_listing_html(listing, worker_id: int, business_name: str, has_website: bool):
    """Log the HTML structure of a listing for debugging"""
    global debug_logger

    if not debug_logging_active or debug_logger is None:
        return

    try:
        # Get outer HTML of the listing
        outer_html = listing.evaluate("el => el.outerHTML")

        # Log a truncated version (first 2000 chars) to avoid huge logs
        truncated_html = outer_html[:2000] + "..." if len(outer_html) > 2000 else outer_html

        debug_logger.debug("-" * 60)
        debug_logger.debug(f"Worker {worker_id} | Business: {business_name} | Has Website: {has_website}")
        debug_logger.debug(f"HTML Structure:\n{truncated_html}")

        # Also log specific selector checks
        website_selectors = [
            'a[data-value="Website"]',
            'a[aria-label*="Website"]',
            'a[href*="website"]',
            'button[data-value="Website"]',
        ]

        selector_results = []
        for selector in website_selectors:
            try:
                el = listing.query_selector(selector)
                selector_results.append(f"  {selector}: {'FOUND' if el else 'NOT FOUND'}")
            except:
                selector_results.append(f"  {selector}: ERROR")

        debug_logger.debug("Website selector checks:\n" + "\n".join(selector_results))

    except Exception as e:
        debug_logger.error(f"Error logging listing HTML: {e}")


def halt_on_100pct_anomaly(page, worker_id: int, city: str, lead_count: int, total_count: int):
    """Save a screenshot and halt when consecutive 100% lead ratio scrolls are detected."""
    global anomaly_halt_triggered

    with anomaly_halt_lock:
        if anomaly_halt_triggered:
            return
        anomaly_halt_triggered = True

    try:
        os.makedirs("logs", exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_city = re.sub(r"[^A-Za-z0-9_-]+", "_", city)
        screenshot_path = os.path.join(
            "logs",
            f"scraper_100pct_anomaly_{safe_city}_W{worker_id}_{timestamp}.png",
        )
        page.screenshot(path=screenshot_path, full_page=True)
        if debug_logger:
            debug_logger.warning(f"Saved anomaly screenshot: {screenshot_path}")
        print(f"\n[DEBUG] Saved anomaly screenshot: {screenshot_path}")
    except Exception as e:
        if debug_logger:
            debug_logger.error(f"Failed to save anomaly screenshot: {e}")
        print(f"\n[DEBUG] Failed to save anomaly screenshot: {e}")
    finally:
        if debug_logger:
            debug_logger.warning(
                "Halting scraper due to consecutive 100% lead ratio scrolls."
            )
        print("\n[DEBUG] Halting scraper due to consecutive 100% lead ratio scrolls.")
        time.sleep(0.5)
        os._exit(1)


scraping_started = False  # Track if scraping has begun

def signal_handler(sig, frame):
    """Handle Ctrl+C gracefully"""
    import os
    print("\n")
    if scraping_started:
        print("=" * 60)
        print("Interrupted! Shutting down...")
        print("(CSV has been saved with all leads collected so far)")
        print("=" * 60)
    else:
        print("Cancelled.")
    os._exit(0)  # Force kill all threads

signal.signal(signal.SIGINT, signal_handler)

# Global lock for thread-safe CSV writing
csv_lock = threading.Lock()
progress_lock = threading.Lock()
proxy_lock = threading.Lock()
csv_initialized = False
cities_completed = 0
total_cities = 0
proxy_list = []
proxy_index = 0
bad_proxies = set()  # Track failed proxies
proxies_exhausted_event = threading.Event()  # Signal when all proxies are bad
proxy_decision_made = threading.Event()  # Signal when user has made a decision
continue_without_proxy = False  # User's decision


def log(message: str):
    """Print timestamped log message"""
    timestamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{timestamp}] {message}")


class ProxyTunnelError(Exception):
    """Raised when Playwright cannot establish a tunnel through the proxy."""


def is_proxy_tunnel_failure(error: Exception) -> bool:
    """Detect Playwright errors that indicate proxy tunnel issues."""
    msg = str(error)
    return "ERR_TUNNEL_CONNECTION_FAILED" in msg or "ERR_PROXY_CONNECTION_FAILED" in msg


def load_proxies(filepath: str) -> list:
    """
    Load proxies from a text file.
    Supported formats:
      - ip:port
      - ip:port:username:password
      - http://ip:port
      - http://username:password@ip:port
    """
    proxies = []
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            proxies.append(parse_proxy(line))
    return proxies


def parse_proxy(proxy_str: str) -> dict:
    """Parse proxy string into Playwright proxy format"""
    proxy_str = proxy_str.strip()

    # Already has protocol
    if proxy_str.startswith("http://") or proxy_str.startswith("https://") or proxy_str.startswith("socks"):
        # Check for username:password in URL format
        if "@" in proxy_str:
            # Format: http://username:password@ip:port
            protocol, rest = proxy_str.split("://", 1)
            auth, server = rest.rsplit("@", 1)
            username, password = auth.split(":", 1)
            return {
                "server": f"{protocol}://{server}",
                "username": username,
                "password": password
            }
        else:
            return {"server": proxy_str}

    # No protocol - parse ip:port or ip:port:user:pass
    parts = proxy_str.split(":")
    if len(parts) == 2:
        # ip:port
        return {"server": f"http://{proxy_str}"}
    elif len(parts) == 4:
        # ip:port:username:password
        ip, port, username, password = parts
        return {
            "server": f"http://{ip}:{port}",
            "username": username,
            "password": password
        }
    else:
        # Unknown format, try as-is
        return {"server": f"http://{proxy_str}"}


def get_next_proxy() -> dict | None:
    """Get next proxy from the list (rotating), skipping bad ones"""
    global proxy_index, proxy_list, bad_proxies, continue_without_proxy

    if not proxy_list:
        return None

    # If user chose to continue without proxies, return None
    if continue_without_proxy:
        return None

    with proxy_lock:
        # Try to find a working proxy (not in bad_proxies)
        attempts = 0
        while attempts < len(proxy_list):
            proxy = proxy_list[proxy_index % len(proxy_list)]
            proxy_index += 1
            attempts += 1

            # Skip if this proxy is blacklisted
            if proxy["server"] not in bad_proxies:
                return proxy

        # All proxies are bad - signal and return None
        return None


def all_proxies_exhausted() -> bool:
    """Check if all proxies have been blacklisted"""
    if not proxy_list:
        return False
    return len(bad_proxies) >= len(proxy_list)


def mark_proxy_bad(proxy: dict):
    """Mark a proxy as bad so it won't be used again"""
    global bad_proxies

    if proxy and "server" in proxy:
        with proxy_lock:
            if proxy["server"] not in bad_proxies:
                bad_proxies.add(proxy["server"])
                remaining = len(proxy_list) - len(bad_proxies)
                print(f"[PROXY] Blacklisted {proxy['server']} ({remaining} proxies remaining)")


def revive_proxies(proxies_to_revive: list):
    """Remove proxies from the blacklist (revive them)"""
    global bad_proxies

    if not proxies_to_revive:
        return

    with proxy_lock:
        revived_count = 0
        for proxy in proxies_to_revive:
            if proxy and "server" in proxy:
                if proxy["server"] in bad_proxies:
                    bad_proxies.remove(proxy["server"])
                    revived_count += 1
        if revived_count > 0:
            print(f"[PROXY] Revived {revived_count} proxies (not their fault - city issue)")


def reload_proxies():
    """Reload proxies from file and clear blacklist"""
    global proxy_list, proxy_index, bad_proxies

    with proxy_lock:
        try:
            proxy_list = load_proxies("proxies.txt")
            proxy_index = 0
            bad_proxies = set()
            print(f"[PROXY] Reloaded {len(proxy_list)} proxies, blacklist cleared")
            return True
        except FileNotFoundError:
            print("[PROXY] proxies.txt not found")
            return False


def test_single_proxy(proxy: dict, timeout: int = 10) -> tuple:
    """Test a single proxy by making a request. Returns (proxy, is_working, response_time)"""
    test_url = "https://www.google.com/generate_204"

    try:
        proxies = {
            "http": proxy["server"],
            "https": proxy["server"]
        }

        # Add auth if present
        if "username" in proxy and "password" in proxy:
            auth_server = proxy["server"].replace("://", f"://{proxy['username']}:{proxy['password']}@")
            proxies = {"http": auth_server, "https": auth_server}

        start_time = time.time()
        response = requests.get(test_url, proxies=proxies, timeout=timeout)
        response_time = time.time() - start_time

        if response.status_code == 204:
            return (proxy, True, response_time)
        else:
            return (proxy, False, 0)
    except Exception:
        return (proxy, False, 0)


def test_all_proxies(proxies: list, max_workers: int = 20) -> tuple:
    """Test all proxies in parallel. Returns (working_proxies_with_times, failed_proxies)"""
    print(f"\nTesting {len(proxies)} proxies (this may take a moment)...")
    print("-" * 40)

    working_proxies = []  # List of (proxy, response_time)
    failed_proxies = []
    tested = 0

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(test_single_proxy, proxy): proxy for proxy in proxies}

        for future in as_completed(futures):
            tested += 1
            proxy, is_working, response_time = future.result()

            if is_working:
                working_proxies.append((proxy, response_time))
                print(f"  [{tested}/{len(proxies)}] ✓ {proxy['server']} ({response_time:.2f}s)")
            else:
                failed_proxies.append(proxy)
                print(f"  [{tested}/{len(proxies)}] ✗ {proxy['server']} (failed)")

    print("-" * 40)
    print(f"Results: {len(working_proxies)} working, {len(failed_proxies)} failed")

    return working_proxies, failed_proxies


def save_proxies_to_file(proxies: list, filepath: str = "proxies.txt"):
    """Save a list of proxy dicts back to the proxies file"""
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("# Proxy List - Cleaned by scraper\n")
        f.write("# Only working proxies below\n\n")
        for proxy in proxies:
            # Extract just the ip:port from the server URL
            server = proxy["server"]
            # Remove http:// or https:// prefix
            if "://" in server:
                server = server.split("://", 1)[1]

            # Handle auth if present
            if "username" in proxy and "password" in proxy:
                f.write(f"{server}:{proxy['username']}:{proxy['password']}\n")
            else:
                f.write(f"{server}\n")


def proxy_test_menu() -> tuple:
    """Test proxies and let user decide what to do. Returns (use_proxy, proxy_list)"""
    global proxy_list

    while True:
        # Load proxies
        try:
            all_proxies = load_proxies("proxies.txt")
            if not all_proxies:
                print("proxies.txt is empty!")
                return handle_no_working_proxies()
        except FileNotFoundError:
            print("proxies.txt not found!")
            return handle_no_working_proxies()

        print(f"\nLoaded {len(all_proxies)} proxies from proxies.txt")

        # Test them
        working_proxies_with_times, failed_proxies = test_all_proxies(all_proxies)

        if not working_proxies_with_times:
            print("\nNo working proxies found!")
            result = handle_no_working_proxies()
            if result[0] == "retry":
                continue
            return result

        # Sort by response time
        working_proxies_with_times.sort(key=lambda x: x[1])

        # Show speed breakdown
        fast = [(p, t) for p, t in working_proxies_with_times if t < 2.0]
        medium = [(p, t) for p, t in working_proxies_with_times if 2.0 <= t < 5.0]
        slow = [(p, t) for p, t in working_proxies_with_times if t >= 5.0]

        print(f"\nSpeed breakdown:")
        print(f"  Fast (<2s):   {len(fast)} proxies")
        print(f"  Medium (2-5s): {len(medium)} proxies")
        print(f"  Slow (>5s):   {len(slow)} proxies")
        print(f"  Failed:       {len(failed_proxies)} proxies")

        # Show results and ask user
        print(f"\n{len(working_proxies_with_times)}/{len(all_proxies)} proxies are working")
        print("\nOptions:")
        print(f"  1. Continue with all {len(working_proxies_with_times)} working proxies")
        print("  2. Continue with proxies faster than a max response time")
        print("  3. Clean proxies.txt (remove failed/slow proxies)")
        print("  4. Edit proxies.txt manually and retest")
        print("  5. Continue without proxies")
        print("  6. Quit")
        print()

        while True:
            choice = input("Enter choice (1/2/3/4/5/6): ").strip()

            if choice == "1":
                # Extract just the proxy dicts (without times)
                final_proxies = [p for p, t in working_proxies_with_times]
                proxy_list = final_proxies
                return True, final_proxies

            elif choice == "2":
                max_time_input = input("Max response time in seconds (e.g. 3.5): ").strip()
                if not max_time_input:
                    print("No value entered. Choose another option.")
                    continue
                try:
                    max_time = float(max_time_input)
                except ValueError:
                    print("Invalid number. Choose another option.")
                    continue

                kept_proxies = [(p, t) for p, t in working_proxies_with_times if t <= max_time]
                removed_slow = len(working_proxies_with_times) - len(kept_proxies)

                if not kept_proxies:
                    print("\nNo proxies meet that speed. Choose another option.")
                    continue

                print(f"\nContinuing with {len(kept_proxies)} proxies (<= {max_time}s)")
                print(f"  - {removed_slow} slower proxies excluded")
                final_proxies = [p for p, t in kept_proxies]
                proxy_list = final_proxies
                return True, final_proxies

            elif choice == "3":
                # Cleanup options
                print("\nCleanup options:")
                print(f"  - {len(failed_proxies)} failed proxies will be removed")

                max_time_input = input("Max response time in seconds (press Enter for no limit): ").strip()

                if max_time_input:
                    try:
                        max_time = float(max_time_input)
                        # Filter by time
                        kept_proxies = [(p, t) for p, t in working_proxies_with_times if t <= max_time]
                        removed_slow = len(working_proxies_with_times) - len(kept_proxies)

                        print(f"\nWill remove:")
                        print(f"  - {len(failed_proxies)} failed proxies")
                        print(f"  - {removed_slow} slow proxies (>{max_time}s)")
                        print(f"  = {len(kept_proxies)} proxies remaining")
                    except ValueError:
                        print("Invalid number, keeping all working proxies")
                        kept_proxies = working_proxies_with_times
                else:
                    kept_proxies = working_proxies_with_times
                    print(f"\nWill remove {len(failed_proxies)} failed proxies")
                    print(f"  = {len(kept_proxies)} proxies remaining")

                if not kept_proxies:
                    print("\nNo proxies would remain! Aborting cleanup.")
                    continue

                confirm = input("\nSave cleaned proxy list? (y/n): ").strip().lower()
                if confirm == "y":
                    final_proxies = [p for p, t in kept_proxies]
                    save_proxies_to_file(final_proxies)
                    print(f"Saved {len(final_proxies)} proxies to proxies.txt")
                    proxy_list = final_proxies
                    return True, final_proxies
                else:
                    print("Cleanup cancelled.")
                    continue

            elif choice == "4":
                print("\nEdit proxies.txt now, then press Enter to retest...")
                input()
                break  # Break inner loop to retest

            elif choice == "5":
                print("\nContinuing without proxies...")
                return False, []

            elif choice == "6":
                print("\nQuitting...")
                exit(0)

            else:
                print("Invalid choice. Enter 1, 2, 3, 4, 5, or 6.")


def handle_no_working_proxies() -> tuple:
    """Handle case when no proxies work"""
    print("\nOptions:")
    print("  1. Edit proxies.txt and retry")
    print("  2. Continue without proxies")
    print("  3. Quit")
    print()

    while True:
        choice = input("Enter choice (1/2/3): ").strip()

        if choice == "1":
            print("\nEdit proxies.txt now, then press Enter to retest...")
            input()
            return ("retry", [])

        elif choice == "2":
            print("\nContinuing without proxies...")
            return (False, [])

        elif choice == "3":
            print("\nQuitting...")
            exit(0)

        else:
            print("Invalid choice. Enter 1, 2, or 3.")


# List of realistic user agents (Chrome on Windows/Mac)
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 11.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
]

# Common screen resolutions
VIEWPORTS = [
    {"width": 1920, "height": 1080},
    {"width": 1366, "height": 768},
    {"width": 1536, "height": 864},
    {"width": 1440, "height": 900},
    {"width": 1280, "height": 720},
    {"width": 1600, "height": 900},
    {"width": 1280, "height": 800},
    {"width": 1280, "height": 1024},
]

# Timezone IDs for variety
TIMEZONES = [
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Phoenix",
]

# Locales
LOCALES = ["en-US", "en-GB", "en-CA", "en-AU"]


def get_random_fingerprint() -> dict:
    """Generate random browser fingerprint to avoid detection"""
    return {
        "user_agent": random.choice(USER_AGENTS),
        "viewport": random.choice(VIEWPORTS),
        "timezone": random.choice(TIMEZONES),
        "locale": random.choice(LOCALES),
    }


def init_csv(filename: str):
    """Initialize CSV file with headers"""
    global csv_initialized
    fieldnames = ["city", "business_name", "rating", "review_count", "address", "phone", "google_maps_url"]
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
    csv_initialized = True


def append_to_csv(data: dict, filename: str):
    """Append a single row to CSV file (thread-safe)"""
    fieldnames = ["city", "business_name", "rating", "review_count", "address", "phone", "google_maps_url"]
    with csv_lock:
        with open(filename, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writerow(data)


def extract_listing_data(listing, page) -> dict | None:
    """Extract data from a single listing element"""
    try:
        # Check if listing has a website button - if so, skip it
        website_button = listing.query_selector('a[data-value="Website"]')
        if website_button:
            return None  # Has website, skip

        # Get business name
        name_el = listing.query_selector(".qBF1Pd.fontHeadlineSmall")
        if not name_el:
            return None
        business_name = name_el.inner_text().strip()

        # Get Google Maps URL
        link_el = listing.query_selector("a.hfpxzc")
        maps_url = link_el.get_attribute("href") if link_el else ""

        # Get rating
        rating_el = listing.query_selector(".MW4etd")
        rating = rating_el.inner_text().strip() if rating_el else "No rating"

        # Get review count
        review_el = listing.query_selector(".UY7F9")
        if review_el:
            review_text = review_el.inner_text().strip()
            review_count = re.sub(r"[^\d]", "", review_text)
        else:
            review_count = "0"

        # Get address and phone from W4Efsd sections
        info_sections = listing.query_selector_all(".W4Efsd")
        address = ""
        phone = ""

        for section in info_sections:
            text = section.inner_text()

            # Look for phone number pattern
            phone_el = section.query_selector(".UsdlK")
            if phone_el:
                phone = phone_el.inner_text().strip()

            # Address is typically in a span without special class
            spans = section.query_selector_all("span")
            for span in spans:
                span_text = span.inner_text().strip()
                if span_text and not span_text.startswith("(") and re.search(r"\d+.*[A-Za-z]", span_text):
                    if "Open" not in span_text and "Closed" not in span_text and "hours" not in span_text.lower():
                        if len(span_text) > 5 and not span_text.startswith("·"):
                            address = span_text
                            break

        return {
            "business_name": business_name,
            "rating": rating,
            "review_count": review_count,
            "address": address,
            "phone": phone,
            "google_maps_url": maps_url
        }

    except Exception as e:
        log(f"Error extracting listing: {e}")
        return None


def handle_consent(page):
    """Handle Google cookie consent popup if it appears"""
    log("Checking for cookie consent popup...")

    consent_selectors = [
        'button:has-text("Accept all")',
        'button:has-text("Accept")',
        'button:has-text("I agree")',
        'button:has-text("Reject all")',
        '[aria-label="Accept all"]',
        'form[action*="consent"] button',
    ]

    for selector in consent_selectors:
        try:
            btn = page.query_selector(selector)
            if btn and btn.is_visible():
                log(f"  Found consent button, clicking...")
                btn.click()
                time.sleep(2)
                return True
        except:
            pass

    log("  No consent popup found (or already accepted)")
    return False


def find_search_box(page):
    """Try multiple selectors to find the search box"""
    selectors = [
        "#searchboxinput",
        'input[name="q"]',
        'input[aria-label="Search Google Maps"]',
        'input[placeholder*="Search"]',
        '#searchbox input',
        'input.searchboxinput',
        'input[id*="searchbox"]',
    ]

    for selector in selectors:
        try:
            el = page.query_selector(selector)
            if el:
                log(f"  Found search box with selector: {selector}")
                return el
        except:
            pass

    return None


def scrape_google_maps(business_type: str, city: str, worker_id: int = 1, shared_filename: str = None, proxy: dict = None, headless: bool = False):
    """Main scraping function"""

    search_query = f"{business_type} in {city}"
    prefix = f"[W{worker_id}]"

    collected_leads = []
    seen_urls = set()

    def wlog(msg):
        """Worker-specific logging"""
        print(f"{prefix} {msg}")

    # Get random fingerprint for this session
    fingerprint = get_random_fingerprint()

    with sync_playwright() as p:
        wlog("Launching browser...")

        # Build launch options - proxy must be set at browser launch level
        launch_options = {"headless": headless}
        if proxy:
            launch_options["proxy"] = proxy
            wlog(f"Proxy: {proxy['server']}")

        browser = p.chromium.launch(**launch_options)

        # Build context options with randomized fingerprint
        context_options = {
            "viewport": fingerprint["viewport"],
            "user_agent": fingerprint["user_agent"],
            "locale": fingerprint["locale"],
            "timezone_id": fingerprint["timezone"],
            "color_scheme": random.choice(["light", "dark", "no-preference"]),
            "device_scale_factor": random.choice([1, 1.25, 1.5, 2]),
        }

        wlog(f"Fingerprint: {fingerprint['viewport']['width']}x{fingerprint['viewport']['height']}, {fingerprint['timezone']}")

        context = browser.new_context(**context_options)
        page = context.new_page()

        # Navigate to Google Maps
        wlog("Navigating to Google Maps...")
        try:
            page.goto("https://www.google.com/maps?hl=en", wait_until="domcontentloaded")
        except Exception as e:
            if is_proxy_tunnel_failure(e):
                wlog(f"ERROR: Proxy tunnel failure ({e})")
                browser.close()
                raise ProxyTunnelError(str(e))
            raise
        wlog("Page loaded, waiting for full render...")
        time.sleep(5)

        # Handle cookie consent if present
        handle_consent(page)
        time.sleep(2)

        # Find search box
        wlog("Looking for search box...")
        search_box = find_search_box(page)

        if not search_box:
            wlog("ERROR: Could not find search box!")
            browser.close()
            raise Exception("Could not find search box")

        # Click and type slowly like a human
        wlog(f"Typing search query: {search_query}")
        search_box.click()
        time.sleep(0.5)

        # Type character by character with small delays
        for char in search_query:
            page.keyboard.type(char)
            time.sleep(random.uniform(0.05, 0.15))

        time.sleep(1)

        # Press Enter to search
        wlog("Submitting search...")
        page.keyboard.press("Enter")

        # Wait for results to load
        wlog("Waiting for results...")
        try:
            page.wait_for_selector('div[role="feed"]', timeout=20000)
            wlog("Results loaded successfully!")
        except PlaywrightTimeout:
            wlog("ERROR: Results feed not found after 20 seconds")
            browser.close()
            raise Exception("Results feed not found")

        time.sleep(3)

        # Find the scrollable results container
        results_container = page.query_selector('div[role="feed"]')
        if not results_container:
            wlog("ERROR: Could not find results container")
            browser.close()
            return []

        wlog("Starting to scroll through results...")
        wlog("-" * 40)

        scroll_count = 0
        previous_listing_count = 0
        no_new_listings_count = 0
        max_no_new_listings = 8  # Stop after 8 scrolls with no new listings loaded
        seen_listing_names = set()  # Track all listings we've processed

        # Track lead ratio for anomaly detection
        consecutive_100pct_scrolls = 0
        min_listings_for_anomaly = 5  # Need at least 5 new listings to trigger

        while True:
            scroll_count += 1

            # Get all current listings
            listings = page.query_selector_all('div[role="article"]')
            current_listing_count = len(listings)

            wlog(f"Scroll #{scroll_count}: {current_listing_count} listings visible")

            # Process each listing
            new_leads_this_scroll = 0
            new_listings_this_scroll = 0
            new_with_website_this_scroll = 0  # Track listings that have websites

            for listing in listings:
                try:
                    # Get business name to track if we've seen this listing
                    name_el = listing.query_selector(".qBF1Pd.fontHeadlineSmall")
                    if not name_el:
                        continue
                    business_name = name_el.inner_text().strip()

                    # Skip if we already processed this listing
                    if business_name in seen_listing_names:
                        continue

                    seen_listing_names.add(business_name)
                    new_listings_this_scroll += 1

                    # Check if it has a website
                    website_button = listing.query_selector('a[data-value="Website"]')
                    if website_button:
                        new_with_website_this_scroll += 1
                        # Log HTML if debug logging is active
                        if debug_logging_active:
                            log_listing_html(listing, worker_id, business_name, has_website=True)
                        continue

                    # Extract full data for leads without website
                    data = extract_listing_data(listing, page)
                    if data and data["google_maps_url"] and data["google_maps_url"] not in seen_urls:
                        seen_urls.add(data["google_maps_url"])
                        data["city"] = city  # Add city field
                        collected_leads.append(data)
                        new_leads_this_scroll += 1

                        wlog(f"  LEAD: {data['business_name']} | {data['phone']}")

                        # Log HTML if debug logging is active
                        if debug_logging_active:
                            log_listing_html(listing, worker_id, business_name, has_website=False)

                        # Append to shared CSV file
                        if shared_filename:
                            append_to_csv(data, shared_filename)

                except Exception as e:
                    continue

            wlog(f"  +{new_listings_this_scroll} listings, +{new_leads_this_scroll} leads (total: {len(collected_leads)})")

            # Check for 100% lead detection anomaly
            if new_listings_this_scroll >= min_listings_for_anomaly:
                if new_with_website_this_scroll == 0 and new_leads_this_scroll == new_listings_this_scroll:
                    # 100% of new listings are leads - suspicious!
                    consecutive_100pct_scrolls += 1

                    if consecutive_100pct_scrolls >= 2:
                        # Two consecutive scrolls with 100% leads - activate debug logging
                        activate_debug_logging(worker_id, city, new_leads_this_scroll, new_listings_this_scroll)

                        # Log a sample of current listings for diagnosis
                        if debug_logging_active:
                            debug_logger.info(f"Logging {min(5, len(listings))} sample listings from current scroll:")
                            for sample_listing in listings[:5]:
                                try:
                                    sample_name_el = sample_listing.query_selector(".qBF1Pd.fontHeadlineSmall")
                                    sample_name = sample_name_el.inner_text().strip() if sample_name_el else "UNKNOWN"
                                    sample_website = sample_listing.query_selector('a[data-value="Website"]')
                                    log_listing_html(sample_listing, worker_id, sample_name, has_website=bool(sample_website))
                                except:
                                    pass
                        halt_on_100pct_anomaly(
                            page, worker_id, city, new_leads_this_scroll, new_listings_this_scroll
                        )
                else:
                    # Reset counter if we find listings with websites
                    consecutive_100pct_scrolls = 0

            # Check if we got new listings (not just leads)
            if new_listings_this_scroll == 0:
                no_new_listings_count += 1
                wlog(f"  No new listings ({no_new_listings_count}/{max_no_new_listings})")

                if no_new_listings_count >= max_no_new_listings:
                    wlog("End of results reached")
                    break
            else:
                no_new_listings_count = 0

            # Scroll down aggressively
            page.evaluate('''
                const feed = document.querySelector('div[role="feed"]');
                if (feed) {
                    feed.scrollTop = feed.scrollHeight;
                }
            ''')

            # Wait for new content to load
            delay = random.uniform(2.5, 4.0)
            time.sleep(delay)

            # Also try scrolling the last element into view to trigger loading
            page.evaluate('''
                const listings = document.querySelectorAll('div[role="article"]');
                if (listings.length > 0) {
                    listings[listings.length - 1].scrollIntoView();
                }
            ''')
            time.sleep(1)

        wlog("-" * 40)
        wlog(f"DONE! {len(collected_leads)} leads found for {city}")

        # Log summary if debug logging is active
        if debug_logging_active and debug_logger:
            total_processed = len(seen_listing_names)
            lead_ratio = (len(collected_leads) / total_processed * 100) if total_processed > 0 else 0
            debug_logger.info("=" * 60)
            debug_logger.info(f"CITY COMPLETE: {city}")
            debug_logger.info(f"  Total listings processed: {total_processed}")
            debug_logger.info(f"  Leads found: {len(collected_leads)}")
            debug_logger.info(f"  Lead ratio: {lead_ratio:.1f}%")
            debug_logger.info(f"  Consecutive 100% scrolls at end: {consecutive_100pct_scrolls}")
            debug_logger.info("=" * 60)

        wlog("Closing browser...")
        time.sleep(2)
        browser.close()

    return collected_leads


def worker_task(worker_id: int, business_type: str, city_queue: queue.Queue, shared_filename: str, use_proxy: bool = False, headless: bool = False):
    """Worker function that processes cities from the queue until empty"""
    global cities_completed, total_cities

    worker_leads = 0
    cities_done = 0
    max_retries = 3  # Retry failed cities up to 3 times with same proxy
    max_proxy_rotations = 2  # Max different proxies to try per city before assuming city is the problem

    while True:
        try:
            city = city_queue.get_nowait()
        except queue.Empty:
            break

        # Update progress
        with progress_lock:
            cities_completed += 1
            current_progress = cities_completed

        print(f"\n[W{worker_id}] Starting city {current_progress}/{total_cities}: {city}")

        # Keep trying this city until success (rotating through proxies)
        success = False
        proxies_tried_for_city = 0  # Track how many different proxies we've tried for this city
        proxies_blacklisted_for_city = []  # Track proxies blacklisted during this city's attempts

        while not success:
            # Check if we've tried too many proxies on this city
            if use_proxy and proxies_tried_for_city >= max_proxy_rotations:
                print(f"[W{worker_id}] City {city} failed with {proxies_tried_for_city} different proxies - likely a city issue, skipping")
                # Revive the proxies we blacklisted - it's not their fault
                revive_proxies(proxies_blacklisted_for_city)
                break

            # Check if we should wait for proxy decision
            if proxies_exhausted_event.is_set():
                print(f"[W{worker_id}] Paused - waiting for proxy decision...")
                proxy_decision_made.wait()

            # Get a proxy (if enabled)
            proxy = None
            if use_proxy and not continue_without_proxy:
                proxy = get_next_proxy()

                # If no proxy available, check if exhausted
                while proxy is None and not continue_without_proxy:
                    if all_proxies_exhausted():
                        # Signal that we need user input
                        if not proxies_exhausted_event.is_set():
                            proxies_exhausted_event.set()
                            print(f"\n[W{worker_id}] All proxies exhausted! Waiting for decision...")

                        # Wait for user decision
                        proxy_decision_made.wait()

                        # After decision, check if we should continue without proxy
                        if continue_without_proxy:
                            break

                        # Try to get proxy again (might have been reloaded)
                        proxy = get_next_proxy()
                    else:
                        # No proxy but not all exhausted - shouldn't happen, but break to avoid infinite loop
                        break

            if proxy:
                proxies_tried_for_city += 1

            proxy_tunnel_error = False
            # Try up to 3 times with this proxy
            for attempt in range(1, max_retries + 1):
                # Check for pause before each attempt
                if proxies_exhausted_event.is_set():
                    print(f"[W{worker_id}] Paused mid-retry - waiting for proxy decision...")
                    proxy_decision_made.wait()
                    break  # Break retry loop to get fresh proxy

                try:
                    result = scrape_google_maps(business_type, city, worker_id, shared_filename, proxy, headless)
                    leads_found = len(result) if result else 0
                    worker_leads += leads_found
                    cities_done += 1
                    print(f"[W{worker_id}] Completed {city}: {leads_found} leads")
                    success = True
                    break  # Success, exit retry loop
                except ProxyTunnelError as e:
                    print(f"[W{worker_id}] PROXY TUNNEL ERROR in {city}: {e}")
                    proxy_tunnel_error = True
                    break
                except Exception as e:
                    print(f"[W{worker_id}] ERROR in {city} (attempt {attempt}/{max_retries}): {e}")
                    if attempt < max_retries:
                        print(f"[W{worker_id}] Retrying...")
                        time.sleep(2)  # Brief pause before retry

            # If we completed retry loop without success
            if not success:
                if proxy:
                    mark_proxy_bad(proxy)

                    if proxy_tunnel_error:
                        # Proxy tunnel error is clearly the proxy's fault, not the city's
                        # Don't count this attempt against the city and don't track for revival
                        proxies_tried_for_city -= 1
                    else:
                        proxies_blacklisted_for_city.append(proxy)  # Track for potential revival

                    # Check if this was the last proxy
                    if all_proxies_exhausted():
                        print(f"[W{worker_id}] Last proxy failed, waiting for decision...")
                        # Don't continue - go back to top of while loop which will handle exhaustion
                        continue
                    else:
                        print(f"[W{worker_id}] Trying {city} with a different proxy ({proxies_tried_for_city}/{max_proxy_rotations})...")
                        time.sleep(1)
                elif not use_proxy or continue_without_proxy:
                    # Running without proxies and failed - skip city
                    print(f"[W{worker_id}] FAILED {city} (no proxy), skipping")
                    break

        city_queue.task_done()

    print(f"\n[W{worker_id}] Worker finished. Processed {cities_done} cities, found {worker_leads} total leads.")
    return worker_leads


def load_cities(filepath: str) -> list:
    """Load cities from a text file"""
    with open(filepath, "r", encoding="utf-8") as f:
        cities = [line.strip() for line in f if line.strip()]
    return cities


def handle_proxy_exhaustion():
    """Handle the case when all proxies are exhausted - prompt user for action"""
    global continue_without_proxy, proxies_exhausted_event, proxy_decision_made

    while True:
        # Wait for signal that proxies are exhausted
        proxies_exhausted_event.wait()

        # Small delay to let all workers pause
        time.sleep(1)

        print("\n" + "=" * 60)
        print("ALL PROXIES HAVE BEEN BLACKLISTED!")
        print("All workers are paused.")
        print("=" * 60)
        print("\nOptions:")
        print("  1. Continue without proxies")
        print("  2. Reload proxies (edit proxies.txt first if needed)")
        print("  3. Quit")
        print()

        while True:
            choice = input("Enter choice (1/2/3): ").strip()

            if choice == "1":
                print("\nContinuing without proxies...")
                continue_without_proxy = True
                # Clear exhaustion event FIRST, then signal workers
                proxies_exhausted_event.clear()
                proxy_decision_made.set()
                time.sleep(0.5)
                proxy_decision_made.clear()
                break

            elif choice == "2":
                print("\nEdit proxies.txt now if needed, then press Enter to reload...")
                input()
                if reload_proxies():
                    print("Proxies reloaded, resuming with new proxies...")
                    # Clear exhaustion event FIRST, then signal workers
                    proxies_exhausted_event.clear()
                    proxy_decision_made.set()
                    time.sleep(0.5)
                    proxy_decision_made.clear()
                    break
                else:
                    print("Failed to reload proxies. Try again.")

            elif choice == "3":
                print("\nQuitting...")
                import os
                os._exit(0)

            else:
                print("Invalid choice. Enter 1, 2, or 3.")


def main():
    global total_cities, cities_completed

    print("=" * 60)
    print("  GOOGLE MAPS LEAD SCRAPER")
    print("  Find businesses without websites")
    print("  Multi-city parallel scraping")
    print("=" * 60)
    print()

    # Load cities from file
    cities_file = "data/us_cities.txt"
    try:
        all_cities = load_cities(cities_file)
        print(f"Loaded {len(all_cities)} cities from {cities_file}")
    except FileNotFoundError:
        print(f"Error: {cities_file} not found")
        return

    # Ask where to start in the list
    print()
    start_from_input = input(f"Start from city # (1-{len(all_cities)}, blank for 1): ").strip()
    if start_from_input:
        try:
            start_from = int(start_from_input)
            if start_from < 1:
                start_from = 1
            elif start_from > len(all_cities):
                start_from = len(all_cities)
        except ValueError:
            print("Invalid number, starting from 1")
            start_from = 1
    else:
        start_from = 1

    # Ask how many cities to use (from the start point)
    remaining_cities = len(all_cities) - start_from + 1
    city_count_input = input(f"How many cities to scrape? (1-{remaining_cities}, blank for all): ").strip()
    if city_count_input:
        try:
            city_count = int(city_count_input)
            if city_count < 1:
                city_count = 1
            elif city_count > remaining_cities:
                city_count = remaining_cities
            cities = all_cities[start_from - 1 : start_from - 1 + city_count]
            print(f"Using cities #{start_from} to #{start_from + len(cities) - 1}")
        except ValueError:
            print("Invalid number, using all remaining cities")
            cities = all_cities[start_from - 1:]
    else:
        cities = all_cities[start_from - 1:]
        if start_from > 1:
            print(f"Using cities #{start_from} to #{len(all_cities)}")

    # Get business type (same for all workers)
    print()
    business_type = input("Enter business type (e.g., plumber, dentist, restaurant): ").strip()
    if not business_type:
        print("Error: Business type is required")
        return

    # Ask about headless mode
    print()
    headless_choice = input("Run in headless mode? (y/n): ").strip().lower()
    headless = headless_choice == "y"

    # Ask about proxies BEFORE workers so user can decide based on proxy count
    print()
    proxy_choice = input("Enable proxy rotation? (y/n): ").strip().lower()

    # Test and load proxies if enabled
    use_proxy = False
    working_proxy_count = 0
    if proxy_choice == "y":
        use_proxy, working_proxies = proxy_test_menu()
        if use_proxy:
            global proxy_list
            proxy_list = working_proxies
            working_proxy_count = len(working_proxies)

    # Get number of workers (after proxy testing so user knows how many proxies are available)
    print()
    if use_proxy and working_proxy_count > 0:
        print(f"(You have {working_proxy_count} working proxies available)")
    try:
        num_workers = int(input("How many workers would you like to spawn? ").strip())
        if num_workers < 1:
            print("Error: Need at least 1 worker")
            return
    except ValueError:
        print("Error: Please enter a valid number")
        return

    # Ask for output filename
    print()
    default_filename = f"leads_{business_type.replace(' ', '_')}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    custom_name = input(f"Output filename (press Enter for default): ").strip()
    if custom_name:
        # Add .csv if not present
        if not custom_name.endswith(".csv"):
            custom_name += ".csv"
        filename = f"inProgressLeads/{custom_name}"
    else:
        filename = f"inProgressLeads/{default_filename}"

    # Show configuration
    print()
    print("=" * 60)
    log("Configuration:")
    log(f"  Business Type: {business_type}")
    log(f"  Workers: {num_workers}")
    log(f"  Cities: {len(cities)}")
    log(f"  Headless: {'Yes' if headless else 'No'}")
    log(f"  Proxies: {'Enabled (' + str(len(proxy_list)) + ' proxies)' if use_proxy else 'Disabled'}")
    log(f"  Output: {filename}")
    print("=" * 60)
    print()

    confirm = input("Start scraping? (y/n): ").strip().lower()
    if confirm != "y":
        print("Cancelled.")
        return

    # Initialize CSV file
    init_csv(filename)

    # Set up progress tracking
    total_cities = len(cities)
    cities_completed = 0

    # Create queue with all cities
    city_queue = queue.Queue()
    for city in cities:
        city_queue.put(city)

    print()
    log(f"Starting {num_workers} workers to process {total_cities} cities...")
    print("=" * 60)

    # Mark that scraping has started (for Ctrl+C message)
    global scraping_started
    scraping_started = True

    # Start proxy exhaustion handler thread if proxies are enabled
    if use_proxy:
        proxy_handler_thread = threading.Thread(target=handle_proxy_exhaustion, daemon=True)
        proxy_handler_thread.start()

    # Start workers
    from concurrent.futures import ThreadPoolExecutor, as_completed

    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        futures = [
            executor.submit(worker_task, i + 1, business_type, city_queue, filename, use_proxy, headless)
            for i in range(num_workers)
        ]

        results = []
        for future in as_completed(futures):
            result = future.result()
            results.append(result)

    # Summary
    print()
    print("=" * 60)
    log("ALL WORKERS COMPLETE")
    print("=" * 60)
    total_leads = sum(results)
    log(f"  Cities processed: {cities_completed}/{total_cities}")
    log(f"  Total leads found: {total_leads}")
    log(f"  Saved to: {filename}")
    print("=" * 60)

    print()
    move_choice = input("Would you like to move leads file to the leads folder? (y/n): ").strip().lower()
    if move_choice == "y":
        leads_dir = "leads"
        os.makedirs(leads_dir, exist_ok=True)
        dest_path = os.path.join(leads_dir, os.path.basename(filename))
        try:
            if os.path.abspath(filename) == os.path.abspath(dest_path):
                print("Leads file is already in the leads folder.")
            else:
                shutil.move(filename, dest_path)
                print(f"Moved to: {dest_path}")
        except Exception as e:
            print(f"Failed to move leads file: {e}")


if __name__ == "__main__":
    main()
