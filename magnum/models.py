"""The records Magnum keeps: leads, site templates and contact form messages."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

# lead.status values
NEW = "new"  # scraped, not reviewed yet
QUALIFIED = "qualified"
DISQUALIFIED = "disqualified"
SOLD = "sold"
REJECTED = "rejected"  # owner said no
FOLLOW_UP = "follow_up"

SELLABLE = (QUALIFIED, FOLLOW_UP)


@dataclass
class Review:
    name: str
    rating: int
    text: str


@dataclass
class Lead:
    business_type: str
    name: str
    city: str  # "Sacramento, CA"
    phone: str
    address: str = ""
    rating: float = 0.0
    review_count: int = 0
    maps_url: str = ""
    source: str = "maps"  # "maps" or "sample"
    status: str = NEW

    # phase 2
    score: int | None = None
    reason: str = ""

    # phase 5, filled in when the site is built
    enriched: bool = False
    description: str = ""
    categories: list[str] = field(default_factory=list)
    hours: dict[str, str] = field(default_factory=dict)  # {"Monday": "7 AM to 6 PM"}
    reviews: list[Review] = field(default_factory=list)
    photos: list[str] = field(default_factory=list)  # paths relative to paths.PHOTOS
    template: str = ""  # template name the current site was rendered with
    slug: str = ""
    live_url: str = ""  # public URL once deployed

    # phase 6
    payment_url: str = ""
    payment_ref: str = ""  # stripe payment link id, or the simulated checkout token
    paid: bool = False
    notes: str = ""

    id: int = 0

    @property
    def priority(self) -> float:
        """Well reviewed businesses first: rating weighted by how many people left one."""
        return round(self.rating * math.log10(self.review_count + 1), 2)

    @property
    def phone_digits(self) -> str:
        return re.sub(r"[^\d+]", "", self.phone)


@dataclass
class Template:
    business_type: str
    name: str  # folder name, e.g. "harbor"
    path: str  # absolute path to the folder holding index.html
    origin: str = "seed"  # "seed" ships with the repo, "ai" was generated
    status: str = "ready"  # "ready" or "retired"
    sold_to: str = ""  # business that bought this design, so nobody else gets it
    id: int = 0


@dataclass
class Message:
    """A contact form submission from a generated site."""

    slug: str
    name: str
    email: str
    phone: str
    message: str
    created_at: str = ""
    id: int = 0


def slugify(*parts: str) -> str:
    text = "-".join(p for p in parts if p).lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")
