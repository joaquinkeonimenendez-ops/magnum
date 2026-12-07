"""User settings, saved as data/config.json by the setup wizard."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields

from magnum import paths


@dataclass
class Config:
    configured: bool = False
    business_type: str = "plumber"

    # "api" uses an Anthropic API key, "claude-cli" reuses a Claude Code login,
    # "none" runs the pipeline on bundled sample output with no AI calls
    ai: str = "none"
    anthropic_api_key: str = ""

    # "local" serves on localhost, "tunnel" adds a public URL with no account,
    # "cloudflare" deploys to Cloudflare Pages after a browser login
    hosting: str = "local"
    cloudflare_project: str = ""
    port: int = 8787

    # empty key means checkout is simulated on the local server
    stripe_api_key: str = ""
    setup_fee_cents: int = 9900
    monthly_cents: int = 2900

    @property
    def api_key(self) -> str:
        return os.environ.get("ANTHROPIC_API_KEY") or self.anthropic_api_key

    @property
    def stripe_key(self) -> str:
        return os.environ.get("STRIPE_API_KEY") or self.stripe_api_key


def load() -> Config:
    if not paths.CONFIG_FILE.exists():
        return Config()
    raw = json.loads(paths.CONFIG_FILE.read_text(encoding="utf-8"))
    known = {f.name for f in fields(Config)}
    return Config(**{k: v for k, v in raw.items() if k in known})


def save(config: Config) -> None:
    paths.ensure_dirs()
    paths.CONFIG_FILE.write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")
