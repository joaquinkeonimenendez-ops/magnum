"""URL slug generation for demo sites."""

import re
import uuid
from typing import Optional

try:
    from slugify import slugify
    HAS_SLUGIFY = True
except ImportError:
    HAS_SLUGIFY = False


def generate_slug(
    business_name: str,
    city: str,
    existing_slugs: Optional[set] = None,
    business_type: Optional[str] = None
) -> str:
    """
    Generate a URL-friendly slug from business name and city.

    Args:
        business_name: The business name
        city: The city name
        existing_slugs: Set of already-used slugs to avoid collisions
        business_type: If provided, used as suffix for collision resolution before UUID
    """
    existing_slugs = existing_slugs or set()
    if HAS_SLUGIFY:
        base = slugify(f"{business_name} {city}", separator='-', lowercase=True)
    else:
        base = _manual_slugify(f"{business_name} {city}")

    # Try base slug first (no suffix needed if unique)
    if base not in existing_slugs:
        return base

    # If collision and business_type provided, try {base}-{business_type}
    if business_type:
        typed_slug = f"{base}-{business_type}"
        if typed_slug not in existing_slugs:
            return typed_slug

    # Fall back to UUID suffix
    while True:
        unique_id = uuid.uuid4().hex[:6]
        slug = f"{base}-{unique_id}"
        if slug not in existing_slugs:
            return slug


def _manual_slugify(text: str) -> str:
    """Fallback slugify function if python-slugify is not installed."""
    text = text.lower()
    replacements = {'&': 'and', '@': 'at', '+': 'plus'}
    for old, new in replacements.items():
        text = text.replace(old, new)
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    text = re.sub(r'\s+', '-', text)
    text = re.sub(r'-+', '-', text)
    text = text.strip('-')
    return text


def generate_unique_id() -> str:
    """Generate a short unique ID for demo URLs."""
    return uuid.uuid4().hex[:8]


def generate_demo_url(base_url: str, slug: str) -> str:
    """Generate the full demo URL."""
    base_url = base_url.rstrip('/')
    return f"{base_url}/{slug}/"
