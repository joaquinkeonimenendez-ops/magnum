"""Where things live on disk.

Everything Magnum writes goes under one data folder, so deleting it resets the app.
"""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
SEED_TEMPLATES = PACKAGE / "seed_templates"
SAMPLE = PACKAGE / "sample"


def _data_root() -> Path:
    override = os.environ.get("MAGNUM_HOME")
    if override:
        return Path(override).expanduser().resolve()
    repo = PACKAGE.parent
    if (repo / "pyproject.toml").exists():
        return repo / "data"
    return Path.home() / ".magnum"


DATA = _data_root()
CONFIG_FILE = DATA / "config.json"
DB_FILE = DATA / "magnum.db"
TEMPLATES = DATA / "templates"  # AI-generated templates: templates/<business_type>/<name>/index.html
RESEARCH = DATA / "research"  # design briefs: research/<business_type>.md
PHOTOS = DATA / "photos"  # scraped photos: photos/<lead_id>/1.jpg
SITES = DATA / "sites"  # rendered sites, this folder is what gets hosted
BIN = DATA / "bin"  # downloaded helper binaries (cloudflared)


def ensure_dirs() -> None:
    for folder in (DATA, TEMPLATES, RESEARCH, PHOTOS, SITES, BIN):
        folder.mkdir(parents=True, exist_ok=True)
