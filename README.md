# Magnum

Magnum is an AI pipeline that sells websites to local businesses that don't have one. It scrapes Google Maps for businesses with no website, then Claude agents do the rest: they score every lead, research what good sites in that industry look like, and write a new site design from scratch. Each lead gets a finished site built from their real photos, hours and reviews, hosted, with a payment link ready before I call them. When a design sells, an agent writes a replacement in the background. I built the original to make sales calls with. This is a cleaned up version anyone can run.

## Install

You need Python 3.11+. That's it.

```sh
git clone https://github.com/joaquinkeonimenendez-ops/magnum
cd magnum
./run.sh          # windows: .\run
```

The first launch asks how to reach Claude, where to host the sites, and how checkout works. Press Enter on all three to run the full pipeline on sample data with no accounts. For a live run, choose your Claude Code login or an Anthropic API key, then run `magnum demo --live` to scrape Google Maps and have Claude qualify the leads and generate the sites.

## Demo

![Magnum running](docs/demo.gif)

The clip above is sped up 2x. The [full video](docs/demo.mp4) runs about two minutes.
