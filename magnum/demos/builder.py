"""Demo website builder for generating static HTML sites."""

from pathlib import Path
from typing import Optional, List
import shutil
import logging

from ..database.models import Lead, Demo, DemoStatus, TemplateVariant, Photo, EnrichedData
from ..database.repository import DemoRepository, LeadRepository, PhotoRepository, TemplateVariantRepository, EnrichedDataRepository
from ..templates.renderer import TemplateRenderer
from .slug_generator import generate_slug, generate_demo_url
from ..enrichment.scraper import GoogleMapsScraper, scrape_lead_sync

try:
    from ..core.debug_logger import log_info, log_debug, log_warning, log_error
except ImportError:
    log_info = lambda msg, **kw: None
    log_debug = lambda msg, **kw: None
    log_warning = lambda msg, **kw: None
    log_error = lambda msg, **kw: None

logger = logging.getLogger(__name__)


class DemoBuilder:
    """Build static HTML demo websites from templates."""

    def __init__(
        self,
        templates_dir: Path,
        output_dir: Path,
        demo_base_url: str,
        business_type: str,
        slug_repo=None
    ):
        self.templates_dir = templates_dir
        self.output_dir = output_dir
        self.demo_base_url = demo_base_url
        self.business_type = business_type
        self.slug_repo = slug_repo  # DemoSlugRepository for flat URL structure
        self.renderer = TemplateRenderer(templates_dir)

        # Ensure output directory exists
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def build_demo(
        self,
        lead: Lead,
        variant: TemplateVariant,
        photos: Optional[List[Photo]] = None,
        enriched: Optional[EnrichedData] = None,
        existing_slugs: Optional[set] = None,
        demo_type: str = 'primary',
        primary_demo: Optional[Demo] = None
    ) -> Optional[Demo]:
        """
        Build a demo website for a lead using the specified template variant.

        Primary and backup demos share the same folder:
        - Primary: index.html
        - Backup: backup.html

        Returns a Demo object with the generated paths and URLs, or None if
        another worker is already handling this lead (race condition).

        Args:
            primary_demo: For backup demos, pass the primary demo to reuse its folder.
        """
        if demo_type == 'backup':
            # Backup demos reuse the primary's folder - no new slug needed
            if not primary_demo:
                raise ValueError("primary_demo required for backup demos")

            base_slug = primary_demo.slug  # Primary's slug (no -backup suffix)
            demo_output_dir = Path(primary_demo.output_folder)
        else:
            # Primary demo - generate slug and register as lock FIRST
            if existing_slugs is None and self.slug_repo:
                existing_slugs = self.slug_repo.get_all_slugs()

            # Generate base slug with business_type for collision resolution
            base_slug = generate_slug(
                lead.business_name,
                lead.city,
                existing_slugs,
                business_type=self.business_type
            )

            # Register slug FIRST as an atomic lock (before creating folder)
            if self.slug_repo:
                success = self.slug_repo.register_slug(base_slug, self.business_type, lead.id)
                if not success:
                    # Slug already registered - check if it's for this lead
                    existing_info = self.slug_repo.get_slug_info(base_slug)
                    if existing_info and existing_info.get('lead_id') == lead.id:
                        # Another worker is already handling this lead - skip
                        return None
                    # Different lead has this slug - shouldn't happen with proper generation
                    # but handle gracefully by returning None
                    return None

            # Create output directory for this demo (flat structure: output/{slug}/)
            demo_output_dir = self.output_dir / base_slug

        demo_output_dir.mkdir(parents=True, exist_ok=True)

        # Render HTML
        html_content = self.renderer.render_template(variant, lead, photos, enriched)

        # Write HTML file - different filename based on demo type
        html_filename = "index.html" if demo_type == 'primary' else "backup.html"
        html_file = demo_output_dir / html_filename

        # Write with explicit flush to ensure file is fully written before opening in browser
        with open(html_file, 'w', encoding='utf-8') as f:
            f.write(html_content)
            f.flush()
            import os
            os.fsync(f.fileno())  # Force OS to write to disk

        # Copy lead photos (only once for primary, backup reuses them)
        # Note: CSS is inline in HTML, no separate assets to copy
        if demo_type == 'primary' and photos:
            self._copy_photos(photos, demo_output_dir)

        # Create owner.txt for contact form email routing (only for primary demos)
        if demo_type == 'primary':
            owner_file = demo_output_dir / "owner.txt"
            with open(owner_file, 'w', encoding='utf-8') as f:
                # Use lead's email if available, otherwise default for testing
                owner_email = getattr(lead, 'email', None) or 'joaquinkeonimenendez@gmail.com'
                f.write(owner_email)

        # Generate URLs (flat structure: /{slug}/)
        local_url = generate_demo_url(self.demo_base_url, base_slug)

        # Create unique database slug (append "-backup" for backup demos to avoid UNIQUE constraint)
        db_slug = f"{base_slug}-backup" if demo_type == 'backup' else base_slug

        # Create Demo object
        demo = Demo(
            lead_id=lead.id,
            template_variant_id=variant.id,
            slug=db_slug,
            output_folder=str(demo_output_dir),
            local_url=local_url,
            status=DemoStatus.READY,
            demo_type=demo_type,
        )

        return demo

    def _copy_photos(self, photos: List[Photo], output_dir: Path) -> None:
        """Copy photos to demo output directory and delete source files."""
        photos_dir = output_dir / "photos"
        photos_dir.mkdir(exist_ok=True)

        source_dirs_to_cleanup = set()

        for photo in photos:
            source = Path(photo.local_path)
            if source.exists():
                dest = photos_dir / source.name
                shutil.copy2(source, dest)
                # Delete source file after successful copy
                source.unlink()
                source_dirs_to_cleanup.add(source.parent)

        # Clean up empty source directories
        for source_dir in source_dirs_to_cleanup:
            try:
                if source_dir.exists() and not any(source_dir.iterdir()):
                    source_dir.rmdir()
            except OSError:
                pass  # Directory not empty or other issue, skip

    def build_buffer_demo(
        self,
        variant: TemplateVariant,
        buffer_position: int,
        placeholder_lead: Optional[Lead] = None
    ) -> Demo:
        """
        Build a buffer demo (not yet assigned to a lead).
        Uses placeholder data for pre-generation.
        """
        if not placeholder_lead:
            placeholder_lead = Lead(
                business_name="Your Business Name",
                city="Your City",
                phone="(555) 123-4567",
                address="123 Main Street",
                rating=5.0,
                review_count=100,
            )

        # Generate a unique slug for buffer item (flat structure)
        slug = f"buffer-{self.business_type}-{buffer_position}"

        # Flat structure: output/{slug}/
        demo_output_dir = self.output_dir / slug
        demo_output_dir.mkdir(parents=True, exist_ok=True)

        html_content = self.renderer.render_template(variant, placeholder_lead)
        html_file = demo_output_dir / "index.html"
        html_file.write_text(html_content, encoding='utf-8')

        self.renderer.copy_static_assets(variant, demo_output_dir)

        # Create owner.txt for contact form email routing
        owner_file = demo_output_dir / "owner.txt"
        owner_file.write_text('joaquinkeonimenendez@gmail.com', encoding='utf-8')

        # Flat URL structure: /{slug}/
        local_url = generate_demo_url(self.demo_base_url, slug)

        # Register buffer slug in global registry
        if self.slug_repo:
            self.slug_repo.register_slug(slug, self.business_type, None)

        demo = Demo(
            lead_id=None,
            template_variant_id=variant.id,
            slug=slug,
            output_folder=str(demo_output_dir),
            local_url=local_url,
            status=DemoStatus.READY,
            is_buffer_item=True,
            buffer_position=buffer_position,
        )

        return demo

    def regenerate_demo(
        self,
        demo: Demo,
        lead: Lead,
        variant: TemplateVariant,
        photos: Optional[List[Photo]] = None,
        enriched: Optional[EnrichedData] = None
    ) -> Demo:
        """Regenerate an existing demo with new lead data (e.g., when assigning buffer demo)."""
        demo_output_dir = Path(demo.output_folder)

        # Re-render with actual lead data
        html_content = self.renderer.render_template(variant, lead, photos, enriched)
        html_file = demo_output_dir / "index.html"
        html_file.write_text(html_content, encoding='utf-8')

        # Copy photos to demo folder
        if photos:
            self._copy_photos(photos, demo_output_dir)

        # Update owner.txt with lead's email if available
        owner_file = demo_output_dir / "owner.txt"
        owner_email = getattr(lead, 'email', None) or 'joaquinkeonimenendez@gmail.com'
        owner_file.write_text(owner_email, encoding='utf-8')

        # Update demo object
        demo.lead_id = lead.id
        demo.status = DemoStatus.ASSIGNED

        return demo

    def cleanup_demo(self, demo: Demo) -> bool:
        """Remove a demo's files from disk and unregister slug."""
        try:
            demo_dir = Path(demo.output_folder)
            if demo_dir.exists():
                shutil.rmtree(demo_dir)

            # Unregister slug from global registry
            if self.slug_repo and demo.slug:
                # Remove -backup suffix if present to get base slug
                base_slug = demo.slug.replace('-backup', '')
                self.slug_repo.unregister_slug(base_slug)

            return True
        except Exception:
            return False


class DemoService:
    """High-level service for demo management."""

    def __init__(
        self,
        demo_repo: DemoRepository,
        lead_repo: LeadRepository,
        photo_repo: PhotoRepository,
        variant_repo: TemplateVariantRepository,
        builder: DemoBuilder,
        enriched_repo: EnrichedDataRepository = None,
        photos_dir: Path = None,
        business_type: str = None,
        on_demo_created: callable = None
    ):
        self.demo_repo = demo_repo
        self.lead_repo = lead_repo
        self.photo_repo = photo_repo
        self.variant_repo = variant_repo
        self.builder = builder
        self.enriched_repo = enriched_repo
        self.photos_dir = photos_dir
        self.business_type = business_type
        self.on_demo_created = on_demo_created  # Callback for auto-deploy

    def get_or_create_demo(self, lead: Lead) -> Optional[Demo]:
        """Get existing demo for lead or create a new one.
        Returns None if no variants are available.
        """
        # Check if lead already has a demo
        existing = self.demo_repo.get_by_lead(lead.id)
        if existing:
            return existing

        # Always enrich first (scrapes Google Maps for photos, hours, etc.)
        enriched_data = self._enrich_lead_if_needed(lead)

        # Try to assign a buffer demo with enriched data
        buffer_demo = self.demo_repo.get_next_buffer_item()
        if buffer_demo:
            return self._assign_buffer_demo(buffer_demo, lead, enriched_data)

        # No buffer demo available - generate new one (may return None if no variants)
        return self._generate_new_demo(lead, enriched_data)

    def _enrich_lead_if_needed(self, lead: Lead) -> Optional[EnrichedData]:
        """
        Auto-enrich lead from Google Maps if not already enriched.
        Returns enriched data if available.
        """
        # Check if already enriched AND has photos
        if self.enriched_repo:
            existing_enriched = self.enriched_repo.get_by_lead(lead.id)
            existing_photos = self.photo_repo.get_by_lead(lead.id) if self.photo_repo else []
            if existing_enriched and existing_photos:
                return existing_enriched

        # If lead is marked enriched but has no photos, we need to re-enrich
        # (photos may have been deleted from disk)

        # Can't enrich without Google Maps URL
        if not lead.google_maps_url:
            logger.debug(f"Lead {lead.id} has no Google Maps URL, skipping enrichment")
            return None

        # Can't enrich without required dependencies
        if not self.enriched_repo or not self.photos_dir or not self.business_type:
            logger.debug("Enrichment dependencies not configured, skipping")
            return None

        logger.info(f"Auto-enriching lead {lead.id}: {lead.business_name}")

        try:
            # Scrape Google Maps data
            result = scrape_lead_sync(
                maps_url=lead.google_maps_url,
                lead_id=lead.id,
                photos_dir=self.photos_dir,
                business_type=self.business_type
            )

            if not result.success:
                logger.warning(f"Enrichment failed for lead {lead.id}: {result.error}")
                return None

            # Save enriched data
            # Convert Review objects to dicts for JSON storage
            reviews_data = [
                {'name': r.name, 'rating': r.rating, 'text': r.text}
                for r in result.reviews
            ] if result.reviews else []

            enriched = EnrichedData(
                lead_id=lead.id,
                hours_json=result.hours,
                is_24_7=result.is_24_7,
                website=result.website,
                description=result.description,
                categories=result.categories,
                photo_count=len(result.photo_urls),
                reviews=reviews_data
            )
            self.enriched_repo.create_or_update(enriched)

            # Photos are already downloaded by scraper - result.photo_urls contains local paths
            # Just create Photo records for them
            for i, local_path in enumerate(result.photo_urls):
                if Path(local_path).exists():
                    photo = Photo(
                        lead_id=lead.id,
                        photo_url='',  # No URL - downloaded directly
                        local_path=local_path,
                        photo_type='general',
                        is_primary=(i == 0)
                    )
                    self.photo_repo.create(photo)

            # Mark lead as enriched
            self.lead_repo.mark_enriched(lead.id)
            lead.is_enriched = True

            logger.info(f"Successfully enriched lead {lead.id} with {len(result.photo_urls)} photos")
            return enriched

        except Exception as e:
            logger.error(f"Error enriching lead {lead.id}: {e}")
            return None

    def _sync_photos_from_disk(self, lead: Lead) -> None:
        """Create Photo records for any photos on disk that aren't in the database."""
        if not self.photos_dir or not self.business_type:
            return

        # Check if photos already exist in database
        existing_photos = self.photo_repo.get_by_lead(lead.id)
        if existing_photos:
            return  # Already have photos

        # Check for photos on disk
        lead_photo_dir = self.photos_dir / self.business_type / str(lead.id)
        if not lead_photo_dir.exists():
            return

        # Find all jpg files and create Photo records
        photo_files = sorted(lead_photo_dir.glob("photo_*.jpg"))
        for i, photo_path in enumerate(photo_files[:6]):  # Max 6
            photo = Photo(
                lead_id=lead.id,
                photo_url='',
                local_path=str(photo_path),
                photo_type='general',
                is_primary=(i == 0)
            )
            self.photo_repo.create(photo)

        if photo_files:
            logger.info(f"Synced {min(len(photo_files), 6)} photos from disk for lead {lead.id}")

    def _assign_buffer_demo(self, demo: Demo, lead: Lead, enriched: Optional[EnrichedData] = None) -> Demo:
        """Assign a buffer demo to a lead and regenerate with real data."""
        self._sync_photos_from_disk(lead)  # Ensure photos are in database
        variant = self.variant_repo.get_by_id(demo.template_variant_id)
        photos = self.photo_repo.get_by_lead(lead.id)

        # Regenerate with real lead data and enriched info
        updated_demo = self.builder.regenerate_demo(demo, lead, variant, photos, enriched)

        # Update in database
        self.demo_repo.assign_to_lead(demo.id, lead.id)
        self.lead_repo.update_demo(lead.id, demo.id, updated_demo.local_url)

        # Mark variant as used
        self.variant_repo.mark_used(variant.id)

        # Trigger auto-deploy callback if configured
        if self.on_demo_created:
            try:
                self.on_demo_created(updated_demo)
            except Exception as e:
                logger.warning(f"Auto-deploy callback failed: {e}")

        return updated_demo

    def _generate_new_demo(self, lead: Lead, enriched: Optional[EnrichedData] = None) -> Optional[Demo]:
        """Generate a new demo for a lead using atomic variant acquisition."""
        # Atomically acquire a variant
        variant = self.variant_repo.acquire_for_demo(demo_id=None)
        if not variant:
            logger.warning("No template variants available for demo generation")
            return None

        self._sync_photos_from_disk(lead)  # Ensure photos are in database
        photos = self.photo_repo.get_by_lead(lead.id)

        try:
            # Build demo with enriched data
            demo = self.builder.build_demo(lead, variant, photos, enriched)

            # Save to database
            demo_id = self.demo_repo.create(demo)
            demo.id = demo_id

            # Update lead
            self.lead_repo.update_demo(lead.id, demo_id, demo.local_url)

            # Update variant with the demo ID
            self._update_variant_demo_id(variant.id, demo_id)

            # Trigger auto-deploy callback if configured
            if self.on_demo_created:
                try:
                    self.on_demo_created(demo)
                except Exception as e:
                    logger.warning(f"Auto-deploy callback failed: {e}")

            return demo

        except Exception as e:
            # If demo generation fails, return variant to pool
            self.variant_repo.return_to_pool(variant.id)
            logger.error(f"Demo generation failed, returned variant to pool: {e}")
            raise

    def _update_variant_demo_id(self, variant_id: int, demo_id: int) -> None:
        """Update the variant's assigned_demo_id after demo creation."""
        from ..database.connection import DatabaseConnection
        # Use raw SQL since we don't have a dedicated method for this
        self.variant_repo.db.execute(f"""
            UPDATE {self.variant_repo.table}
            SET assigned_demo_id = ?
            WHERE id = ?
        """, (demo_id, variant_id))
        self.variant_repo.db.commit()
