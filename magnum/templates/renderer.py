"""Jinja2 template rendering for demo websites."""

from pathlib import Path
from typing import List, Optional, Dict, Any
import shutil

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..database.models import Lead, TemplateVariant, Photo, EnrichedData


class TemplateRenderer:
    """Render Jinja2 templates with business data."""

    def __init__(self, templates_base_path: Path):
        self.templates_base_path = templates_base_path
        self.env = Environment(
            loader=FileSystemLoader(str(templates_base_path)),
            autoescape=select_autoescape(['html', 'xml'])
        )

    def get_template_context(
        self,
        lead: Lead,
        photos: Optional[List[Photo]] = None,
        enriched: Optional[EnrichedData] = None
    ) -> Dict[str, Any]:
        """Build the context dictionary for template rendering."""
        # Transform photos to use relative paths (photos are copied to demo/photos/)
        # Create objects with local_path attribute for template compatibility
        photo_objects = []
        if photos:
            for photo in photos:
                if photo.local_path:
                    # Use relative path: photos/filename.jpg
                    filename = Path(photo.local_path).name
                    photo_objects.append({
                        'local_path': f"photos/{filename}",
                        'is_primary': photo.is_primary,
                    })

        context = {
            'business_name': lead.business_name,
            'city': lead.city,
            'phone': lead.phone,
            'address': lead.address,
            'rating': lead.rating,
            'review_count': lead.review_count,
            'google_maps_url': lead.google_maps_url,
            'phone_formatted': self._format_phone(lead.phone) if lead.phone else None,
            'photos': photo_objects,
            'has_photos': bool(photo_objects),
            'hours': enriched.hours_json if enriched else {},  # Empty dict instead of None
            'is_24_7': enriched.is_24_7 if enriched else False,  # True if business is open 24/7
            'description': enriched.description if enriched else None,
            'categories': enriched.categories if enriched else None,
            'website': enriched.website if enriched else None,
            'reviews': enriched.reviews if enriched else [],  # List of {name, rating, text}
        }
        return context

    def _format_phone(self, phone: str) -> str:
        """Format phone number for tel: links."""
        return ''.join(c for c in phone if c.isdigit() or c == '+')

    def render_template(
        self,
        variant: TemplateVariant,
        lead: Lead,
        photos: Optional[List[Photo]] = None,
        enriched: Optional[EnrichedData] = None
    ) -> str:
        """Render the main template file for a variant."""
        template_path = f"{variant.folder_path}/index.html"
        template = self.env.get_template(template_path)
        context = self.get_template_context(lead, photos, enriched)
        html_content = template.render(**context)

        # Prepend variant info comment for debugging
        variant_comment = f"<!-- VARIANT: {variant.variant_name} | ID: {variant.id} | PATH: {variant.folder_path} -->\n"
        return variant_comment + html_content

    def copy_static_assets(self, variant: TemplateVariant, output_dir: Path) -> None:
        """Copy CSS and other static assets to output directory."""
        variant_dir = self.templates_base_path / variant.folder_path
        css_source = variant_dir / "style.css"
        if css_source.exists():
            shutil.copy2(css_source, output_dir / "style.css")
        assets_source = variant_dir / "assets"
        if assets_source.exists():
            assets_dest = output_dir / "assets"
            if assets_dest.exists():
                shutil.rmtree(assets_dest)
            shutil.copytree(assets_source, assets_dest)


class VariantManager:
    """Manage template variants for a business type."""

    def __init__(self, templates_base_path: Path, business_type: str):
        self.base_path = templates_base_path
        self.business_type = business_type
        self.variants_path = templates_base_path / business_type

    def discover_variants(self) -> List[Dict[str, str]]:
        """Discover available template variants from the filesystem."""
        variants = []
        if not self.variants_path.exists():
            return variants
        for item in self.variants_path.iterdir():
            # Skip _master directory and _retired variants
            if item.is_dir() and item.name != "_master" and not item.name.endswith("_retired"):
                template_file = item / "index.html"
                completed_file = item / "completed.txt"
                # Only include variants that have both index.html AND completed.txt
                # completed.txt is created by the agent as proof of completion
                if template_file.exists() and completed_file.exists():
                    variants.append({
                        'variant_name': item.name,
                        'folder_path': f"{self.business_type}/{item.name}",
                        'style_description': self._get_style_description(item.name),
                    })
        return variants

    def _get_style_description(self, variant_name: str) -> str:
        """Generate a style description based on variant name."""
        descriptions = {
            'modern_blue': 'Clean, modern design with blue accents',
            'warm_orange': 'Friendly, warm design with orange accents',
            'professional_gray': 'Corporate, trustworthy gray theme',
            'green_nature': 'Natural, eco-friendly green aesthetic',
            'bold_red': 'Strong, confident red design',
        }
        return descriptions.get(variant_name, f'{variant_name.replace("_", " ").title()} style')

    def ensure_variants_in_db(self, variant_repo) -> int:
        """Ensure all filesystem variants are registered in the database."""
        discovered = self.discover_variants()
        count = 0
        for variant_info in discovered:
            existing = variant_repo.db.fetchone(
                f"SELECT id FROM {variant_repo.table} WHERE variant_name = ?",
                (variant_info['variant_name'],)
            )
            if not existing:
                from ..database.models import TemplateVariant
                variant = TemplateVariant(
                    variant_name=variant_info['variant_name'],
                    folder_path=variant_info['folder_path'],
                    style_description=variant_info['style_description'],
                )
                variant_repo.create(variant)
                count += 1
        return count
