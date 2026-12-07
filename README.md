# Magnum

Magnum is an AI pipeline that sells websites to local businesses that don't have one. It scrapes Google Maps for businesses with no website, then Claude agents do the rest: they score every lead, research what good sites in that industry look like, and write a new site design from scratch. Each lead gets a finished site built from their real photos, hours and reviews, hosted, with a payment link ready before I call them. When a design sells, an agent writes a replacement in the background. I built the original to make sales calls with. This is a cleaned up version anyone can run.

## Install

You need Python 3.11+. That's it.

```sh
git clone https://github.com/joaquinkeonimenendez-ops/magnum
cd magnum
./run.sh          # windows: .\run
```

It asks three questions on first launch (Claude, hosting, checkout). Hit Enter on all three to run the whole thing on sample data with no accounts. To see the AI part for real, pick your Claude Code login or an API key and run `magnum demo --live`.

## Demo

![Magnum running](docs/demo.gif)

[Full video](docs/demo.mp4)
