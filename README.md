# Magnum

Magnum sells websites to local businesses that don't have one. It scrapes Google Maps for businesses with no website listed, has Claude decide which ones are worth calling, builds each of them a finished site from their real photos, hours and reviews, hosts it, and hands me a sales console with the demo and a payment link ready before I pick up the phone.

I built the original to make sales calls with. This is a rewrite of it that you can run yourself in a couple of minutes.

![Magnum running all six phases](docs/demo.gif)

That clip is sped up. The [full two minute run](docs/demo.mp4) is in `docs/`.

## Run it

You need Python 3.11 or newer. Nothing else.

```sh
git clone https://github.com/joaquinkeonimenendez-ops/magnum
cd magnum
./run.sh          # Windows: .\run
```

If you use [uv](https://docs.astral.sh/uv/), `uv run magnum` does the same thing.

The first launch asks three questions. Every one has an answer that needs no account, so you can press Enter three times and watch the whole pipeline run on bundled sample data.

| Question | No-account answer | The real thing |
|---|---|---|
| How to reach Claude | Skip it. Scoring uses a few plain rules and the bundled templates are used. | Your existing Claude Code login (no key to paste), or an Anthropic API key. |
| Where to host the sites | Your own machine, on localhost. | A public link through a Cloudflare quick tunnel (still no account), or Cloudflare Pages after a browser login. |
| How checkout works | A simulated checkout page served locally. | Stripe test mode. Paste a `sk_test_` key. |

Change any answer later with `magnum setup`. `magnum doctor` shows what it found on your machine.

## What it does

Pick a phase from the menu, or choose "Run phases 1-5 end to end".

1. **Lead generation.** A few headless browser tabs search Google Maps city by city and keep the businesses that have a phone number and no website. The first live scrape downloads Chromium once. Sample mode replays 40 fictional plumbers instead and says so on screen.
2. **Lead qualification.** One Haiku call per lead, ten at a time. Each lead gets a score from 0 to 100 and a one-line reason. 75 and up moves on.
3. **Web design research.** Claude searches for real sites in the industry, reads them, and writes a design brief to `data/research/`.
4. **Template generation.** Claude turns the brief into a single-file Jinja template. Magnum renders it against a full lead and an empty one, checks it against the template rules, and sends any problems back for one fix before accepting it.
5. **Build and deploy.** Each qualified lead gets a static site built from its Maps profile (photos, hours, reviews), then the folder goes to whichever host you picked.
6. **Sell.** A console with the lead on top and the actions underneath. Call, open the demo, create a payment link, mark it sold. The payment status updates on its own while you're on the phone.

When a site sells, that design is retired so the buyer is the only business with it. Every other lead moves to the next design, and Claude starts on a replacement in the background. I only pay for a new template after a sale.

Each phase also runs on its own:

```sh
magnum scrape --cities "Sacramento, CA; Tucson, AZ" --limit 20
magnum qualify
magnum research
magnum generate
magnum deploy --limit 10
magnum sell
magnum demo            # phases 1-5, then the sales console
magnum demo --live     # same, scraping Google Maps instead of sample leads
```

## How it's put together

```
magnum/
  cli.py, pipeline.py, session.py   entry point, the six phases as functions, shared state
  phases/     scrape, qualify, research, generate, deploy, sell
  maps/       Playwright code for Google Maps search and profile pages
  llm/        one interface, two backends (Anthropic API, Claude Code CLI)
  sites/      template rules and validator, renderer, local server, tunnel, Cloudflare Pages, design rotation
  payments/   Stripe payment links, or the simulated checkout
  store.py    SQLite, three tables
  ui/         terminal output helpers, setup wizard, menu
```

A few decisions worth explaining:

- **One LLM interface.** Phases call `llm.complete(prompt, tier=..., web_search=...)` and don't know whether an API key or a Claude Code login is behind it. The CLI backend runs `claude -p` in an empty folder with only the web tools allowed.
- **Templates are untrusted input.** A model writes them, and the text that fills them comes from the web. They render in Jinja's sandbox with autoescape on, and nothing becomes the active design until the validator passes it.
- **No webhooks.** The original needed the Stripe CLI running to forward webhooks to a local port. This version asks Stripe whether the payment link has a completed checkout, every few seconds, only for the lead on screen.
- **Hosting has three levels.** Local, a tunnel that needs no account, and Cloudflare Pages through `npx wrangler` so nothing has to be installed globally. Magnum downloads `cloudflared` itself the first time you pick the tunnel.
- **Everything it writes goes in `data/`.** Delete the folder, or run `magnum reset`, to start over.

## What I cut from the original

The tool I sell with has proxies and browser fingerprint rotation for scraping at volume, a table per business type, primary and backup demos for every lead, an email worker for contact forms, Discord alerts, and fifteen actions in the sales console. None of that helps you understand the idea, and it made setup take an afternoon. This version keeps the pipeline and drops the rest.

## Things to know

- Live scraping reads public Google Maps listings at a small scale with delays. Google may show a captcha, in which case Magnum stops and tells you. Keep it small.
- The sample businesses, their reviews and their 555 phone numbers are made up.
- Only Stripe test keys are accepted. A live key is refused before any request is made.
- The tunnel URL lasts as long as Magnum is running. Use Cloudflare Pages for a link that stays up. Deploying to a Pages project that already exists replaces what it serves, and setup asks before doing that.
- Research and template generation take one to two minutes each on Sonnet.

## Tests

```sh
uv run pytest
```

About 210 tests, all offline, under 15 seconds.
