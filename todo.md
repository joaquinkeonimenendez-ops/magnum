# TODO

## Playwright Focus/Headless Issue

Eventually we need to figure out how to stop Playwright from unfocusing the active window without using headless mode, OR find a way to use headless mode while still getting the full hours details to load properly.

**Current situation:**
- Headed mode is required because Google Maps doesn't fully load business hours in headless mode
- The current workaround uses window positioning (`--window-position=-32000,-32000`) and various flags to minimize focus stealing
- This still occasionally causes focus issues

**Potential solutions to investigate:**
- [ ] Try using a virtual display (Xvfb on Linux, similar on Windows)
- [ ] Investigate if specific user-agent or browser flags can make headless work with full data loading
- [ ] Look into Playwright's `--headless=new` Chrome flag (newer headless mode)
- [ ] Consider using a separate desktop/virtual machine for scraping
- [ ] Explore if the hours data can be fetched via Google Maps API instead of scraping
