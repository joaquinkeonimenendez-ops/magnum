"""Test headed but minimized/off-screen."""

import asyncio
import sys
from playwright.async_api import async_playwright

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

URL = "https://www.google.com/maps/place/Goettl+Air+Conditioning+and+Plumbing+-+Las+Vegas+NV/data=!4m7!3m6!1s0x80c8c7963280683d:0xa5d80d98fdcd1ed2!8m2!3d36.0738902!4d-115.2343958!16s%2Fg%2F11ckkx7xt0!19sChIJPWiAMpbHyIAR0h7N_ZgN2KU?authuser=0&hl=en&rclk=1"


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=['--window-position=-2000,-2000']
        )
        page = await browser.new_page()

        await page.goto(URL)
        await page.wait_for_load_state('networkidle')
        await asyncio.sleep(1)

        rows = await page.query_selector_all('tr.y0skZc')

        expand = await page.query_selector('.OMl5r[aria-expanded="false"]')
        if expand:
            await expand.click()
            await asyncio.sleep(1)

        await page.reload()
        await page.wait_for_load_state('networkidle')
        await asyncio.sleep(2)

        rows = await page.query_selector_all('tr.y0skZc')

        expand = await page.query_selector('.OMl5r[aria-expanded="false"]')
        if expand:
            await expand.click()
            await asyncio.sleep(1)

        rows = await page.query_selector_all('tr.y0skZc')

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
