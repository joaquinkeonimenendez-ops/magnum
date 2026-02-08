"""Background worker for pre-generating demos for upcoming leads."""

import threading
import time
from pathlib import Path
from typing import Optional
import logging

from ..database.connection import DatabaseConnection
from ..database.repository import DemoRepository, LeadRepository, TemplateVariantRepository, PhotoRepository, EnrichedDataRepository
from ..database.models import Photo, EnrichedData, LeadStatus
from ..demos.builder import DemoBuilder
from ..enrichment.scraper import scrape_lead_sync
from ..core.race_logger import race_log

logger = logging.getLogger(__name__)


def demo_buffer_worker(
    db: DatabaseConnection,
    business_type: str,
    builder: DemoBuilder,
    target_size: int,
    stop_event: threading.Event,
    photos_dir: Path = None,
    check_interval: float = 5.0,
    worker_id: int = 0,
    num_workers: int = 1,
    stripe_client=None,
    sort_ascending: bool = False
) -> None:
    """
    Background worker that pre-generates demos for upcoming leads.

    Args:
        db: Database connection
        business_type: Business type to manage demos for
        builder: DemoBuilder instance
        target_size: Number of leads ahead to pre-generate demos for
        stop_event: Event to signal worker to stop
        photos_dir: Directory for storing scraped photos
        check_interval: Seconds between checks
        stripe_client: Optional StripePaymentClient for generating payment links
        sort_ascending: If True, sort leads lowest to highest priority
    """
    demo_repo = DemoRepository(db, business_type)
    lead_repo = LeadRepository(db, business_type, sort_ascending=sort_ascending)
    variant_repo = TemplateVariantRepository(db, business_type)
    photo_repo = PhotoRepository(db, business_type)
    enriched_repo = EnrichedDataRepository(db, business_type)

    race_log(worker_id, "WORKER_START", details=f"type={business_type}")

    while not stop_event.is_set():
        try:
            # Get active and backup variants (queue_position 1 and 2)
            active_variant = variant_repo.get_active()
            backup_variant = variant_repo.get_next()

            if not active_variant:
                # No active variant available, skip this iteration
                pass
            else:
                # Check how many pending leads need demos (only top N in queue)
                leads_without_demos = lead_repo.get_pending_without_demos(buffer_size=target_size)

                # If buffer is full (no leads need demos), skip this iteration
                if not leads_without_demos:
                    pass
                # Simple strategy: Each worker picks the lead at index = worker_id
                # If there are 3 leads, workers 0-2 work, workers 3-4 skip
                # If there are 7 leads, workers 0-4 work on first 5, then workers 0-1 work on remaining 2
                elif worker_id >= len(leads_without_demos):
                    pass  # This worker is not needed for this batch
                else:
                    # Pick the lead at this worker's index
                    lead = leads_without_demos[worker_id]
                    race_log(worker_id, "PICK_LEAD", lead.id)

                    # Check if lead already has primary and backup demos
                    primary_demo = demo_repo.get_primary_for_lead(lead.id)
                    backup_demo = demo_repo.get_backup_for_lead(lead.id)

                    if primary_demo and backup_demo:
                        pass  # Lead already has both demos, skip to next iteration

                    # Enrich lead if possible (scrape Google Maps for photos)
                    elif photos_dir and lead.google_maps_url and not lead.is_enriched:
                        # Try to claim this lead for scraping (prevents duplicate scrapes)
                        if not lead_repo.claim_for_scrape(lead.id):
                            race_log(worker_id, "CLAIM_FAILED", lead.id)
                            continue  # Another worker is already scraping this lead

                        race_log(worker_id, "CLAIM_OK", lead.id)
                        enriched, was_ignored = _enrich_lead(
                            lead, photos_dir, business_type,
                            lead_repo, photo_repo, enriched_repo,
                            worker_id
                        )
                        if was_ignored:
                            pass  # Skip this lead, it was auto-ignored
                        else:
                            # RE-CHECK after enrichment (race condition: another worker may have built demos during the 30s scrape)
                            primary_demo = demo_repo.get_primary_for_lead(lead.id)
                            backup_demo = demo_repo.get_backup_for_lead(lead.id)

                            if primary_demo and backup_demo:
                                pass  # Another worker already created demos during enrichment
                            else:
                                # Get photos for the lead (may have been added by enrichment)
                                photos = photo_repo.get_by_lead(lead.id)

                                # Build primary demo if needed
                                primary_failed = False
                                if not primary_demo:
                                    # Re-fetch active variant right before use (prevents race condition with sales)
                                    current_active = variant_repo.get_active()
                                    if not current_active:
                                        # No active variant available, skip this iteration
                                        logger.info(f"No active variant available for lead {lead.id}, skipping")
                                        continue

                                    try:
                                        race_log(worker_id, "BUILD_PRIMARY", lead.id)
                                        # Use freshly fetched variant, not stale reference
                                        primary_demo = builder.build_demo(lead, current_active, photos, enriched, demo_type='primary')
                                        if primary_demo is None:
                                            # Another worker is handling this lead - skip
                                            race_log(worker_id, "BUILD_SKIPPED", lead.id)
                                            continue
                                        demo_id = demo_repo.create(primary_demo)
                                        lead_repo.update_demo(lead.id, demo_id, primary_demo.local_url)
                                        variant_repo.mark_used(current_active.id)
                                        race_log(worker_id, "BUILD_DONE", lead.id)

                                        # Generate Stripe payment link if client is available
                                        _generate_payment_link(lead, primary_demo, stripe_client, lead_repo, business_type)
                                    except Exception as e:
                                        # Handle duplicate key error gracefully (race condition between workers)
                                        if "UNIQUE constraint" in str(e):
                                            race_log(worker_id, "BUILD_CONFLICT", lead.id)
                                        else:
                                            # Log other errors and mark primary as failed
                                            logger.error(f"Failed to create primary demo for lead {lead.id}: {e}")
                                            primary_failed = True

                                # Build backup demo if needed (only if primary exists and backup variant exists)
                                # Re-fetch primary_demo to get the one from DB if we just created it or another worker did
                                if not primary_failed and backup_variant:
                                    primary_demo = demo_repo.get_primary_for_lead(lead.id)
                                    backup_demo = demo_repo.get_backup_for_lead(lead.id)

                                    if primary_demo and not backup_demo:
                                        # Re-fetch backup variant right before use
                                        current_backup = variant_repo.get_next()
                                        if not current_backup:
                                            # No backup variant available, skip backup creation
                                            logger.info(f"No backup variant available for lead {lead.id}, skipping backup")
                                            continue

                                        try:
                                            race_log(worker_id, "BUILD_BACKUP", lead.id)
                                            # Use freshly fetched variant, not stale reference
                                            backup_demo = builder.build_demo(lead, current_backup, photos, enriched, demo_type='backup', primary_demo=primary_demo)
                                            if backup_demo:
                                                demo_repo.create(backup_demo)
                                                variant_repo.mark_used(current_backup.id)
                                                race_log(worker_id, "BUILD_DONE", lead.id)
                                        except Exception as e:
                                            # Handle duplicate key error gracefully (race condition between workers)
                                            if "UNIQUE constraint" in str(e):
                                                race_log(worker_id, "BUILD_CONFLICT", lead.id)
                                            else:
                                                # Log other errors
                                                logger.error(f"Failed to create backup demo for lead {lead.id}: {e}")
                    else:
                        # Lead doesn't need enrichment, just build demos
                        photos = photo_repo.get_by_lead(lead.id)
                        # Fetch existing enriched data if lead was previously enriched
                        enriched = enriched_repo.get_by_lead(lead.id) if lead.is_enriched else None

                        # Build primary demo if needed
                        primary_failed = False
                        if not primary_demo:
                            # Re-fetch active variant right before use (prevents race condition with sales)
                            current_active = variant_repo.get_active()
                            if not current_active:
                                # No active variant available, skip this iteration
                                logger.info(f"No active variant available for lead {lead.id}, skipping")
                                continue

                            try:
                                race_log(worker_id, "BUILD_PRIMARY", lead.id)
                                # Use freshly fetched variant, not stale reference
                                primary_demo = builder.build_demo(lead, current_active, photos, enriched, demo_type='primary')
                                if primary_demo is None:
                                    # Another worker is handling this lead - skip
                                    race_log(worker_id, "BUILD_SKIPPED", lead.id)
                                    continue
                                demo_id = demo_repo.create(primary_demo)
                                lead_repo.update_demo(lead.id, demo_id, primary_demo.local_url)
                                variant_repo.mark_used(current_active.id)
                                race_log(worker_id, "BUILD_DONE", lead.id)

                                # Generate Stripe payment link if client is available
                                _generate_payment_link(lead, primary_demo, stripe_client, lead_repo, business_type)
                            except Exception as e:
                                # Handle duplicate key error gracefully (race condition between workers)
                                if "UNIQUE constraint" in str(e):
                                    race_log(worker_id, "BUILD_CONFLICT", lead.id)
                                else:
                                    # Log other errors and mark primary as failed
                                    logger.error(f"Failed to create primary demo for lead {lead.id}: {e}")
                                    primary_failed = True

                        # Build backup demo if needed (only if primary exists and backup variant exists)
                        # Re-fetch primary_demo to get the one from DB if we just created it or another worker did
                        if not primary_failed and backup_variant:
                            primary_demo = demo_repo.get_primary_for_lead(lead.id)
                            backup_demo = demo_repo.get_backup_for_lead(lead.id)

                            if primary_demo and not backup_demo:
                                # Re-fetch backup variant right before use
                                current_backup = variant_repo.get_next()
                                if not current_backup:
                                    # No backup variant available, skip backup creation
                                    logger.info(f"No backup variant available for lead {lead.id}, skipping backup")
                                    continue

                                try:
                                    race_log(worker_id, "BUILD_BACKUP", lead.id)
                                    # Use freshly fetched variant, not stale reference
                                    backup_demo = builder.build_demo(lead, current_backup, photos, enriched, demo_type='backup', primary_demo=primary_demo)
                                    if backup_demo:
                                        demo_repo.create(backup_demo)
                                        variant_repo.mark_used(current_backup.id)
                                        race_log(worker_id, "BUILD_DONE", lead.id)
                                except Exception as e:
                                    # Handle duplicate key error gracefully (race condition between workers)
                                    if "UNIQUE constraint" in str(e):
                                        race_log(worker_id, "BUILD_CONFLICT", lead.id)
                                    else:
                                        # Log other errors
                                        logger.error(f"Failed to create backup demo for lead {lead.id}: {e}")

        except:
            pass
        finally:
            # ALWAYS sleep between iterations to stay responsive
            stop_event.wait(timeout=0.5)


def _generate_payment_link(lead, demo, stripe_client, lead_repo, business_type):
    """Generate Stripe payment links for a lead after demo is created."""
    if not stripe_client:
        return  # No Stripe client configured

    # Skip if lead already has both payment links
    if lead.stripe_payment_link and lead.stripe_payment_link_discount:
        return

    try:
        demo_url = demo.local_url if demo else None

        if not lead.stripe_payment_link:
            standard = stripe_client.create_payment_link(
                business_name=lead.business_name,
                city=lead.city,
                lead_id=lead.id,
                business_type=business_type,
                demo_url=demo_url,
                setup_fee_cents=stripe_client.SETUP_FEE_STANDARD,
                pricing_tier="standard",
            )
            if standard.success and standard.payment_link:
                lead_repo.update_payment_links(lead.id, standard_link=standard.payment_link)
                logger.info(f"Generated standard payment link for lead {lead.id}: {lead.business_name}")
            else:
                logger.error(f"Failed to generate standard payment link for lead {lead.id}: {standard.error}")

        if not lead.stripe_payment_link_discount:
            discount = stripe_client.create_payment_link(
                business_name=lead.business_name,
                city=lead.city,
                lead_id=lead.id,
                business_type=business_type,
                demo_url=demo_url,
                setup_fee_cents=stripe_client.SETUP_FEE_DISCOUNT,
                pricing_tier="discount",
            )
            if discount.success and discount.payment_link:
                lead_repo.update_payment_links(lead.id, discount_link=discount.payment_link)
                logger.info(f"Generated discount payment link for lead {lead.id}: {lead.business_name}")
            else:
                logger.error(f"Failed to generate discount payment link for lead {lead.id}: {discount.error}")

    except Exception as e:
        logger.error(f"Error generating payment link for lead {lead.id}: {e}")


def _enrich_lead(lead, photos_dir, business_type, lead_repo, photo_repo, enriched_repo, worker_id: int = -1):
    """Enrich a lead by scraping Google Maps for photos and data.
    Returns (enriched_data, was_ignored_or_rejected) tuple.
    was_ignored_or_rejected is True if lead was auto-ignored (closed) or auto-rejected (has website).
    """
    try:
        race_log(worker_id, "SCRAPE_START", lead.id)
        result = scrape_lead_sync(
            maps_url=lead.google_maps_url,
            lead_id=lead.id,
            photos_dir=photos_dir,
            business_type=business_type,
            business_name=lead.business_name,
            city=lead.city,
            phone=lead.phone
        )
        race_log(worker_id, "SCRAPE_END", lead.id)

        # NOTE: Website check removed - now handled via "Filter by Website" in qualify leads menu

        # Check for auto-ignore: business is currently closed
        if result.is_closed:
            print(f"[Auto-IGNORE] {lead.business_name} - business is closed")
            lead_repo.mark_ignored(lead.id, notes="Auto-ignored: Business is currently closed")
            return None, True  # Ignored - skip demo creation

        # Check for auto-ignore: no hours listed (likely inactive or not a real business)
        if not result.hours:
            print(f"[Auto-IGNORE] {lead.business_name} - no hours listed")
            lead_repo.mark_ignored(lead.id, notes="Auto-ignored: No hours listed")
            return None, True  # Ignored - skip demo creation

        if not result.success:
            # Scrape failed - skip this lead for now but don't auto-ignore
            print(f"[Scrape failed] {lead.business_name} - will retry later")
            return None, False  # Not ignored, just skipped

        # Save enriched data
        # Convert Review objects to dicts for JSON storage
        reviews_data = [
            {'name': r.name, 'rating': r.rating, 'text': r.text}
            for r in result.reviews
        ] if result.reviews else []

        # Convert WebResult objects to dicts for JSON storage
        web_results_data = [
            {'title': w.title, 'url': w.url}
            for w in result.web_results
        ] if result.web_results else []

        enriched = EnrichedData(
            lead_id=lead.id,
            hours_json=result.hours,
            is_24_7=result.is_24_7,
            website=result.website,
            description=result.description,
            categories=result.categories,
            photo_count=len(result.photo_urls),
            reviews=reviews_data,
            qualification_web_results=web_results_data
        )
        enriched_repo.create_or_update(enriched)

        # Save photo records (photos are already downloaded by scraper)
        # result.photo_urls contains local file paths, not URLs
        for i, local_path in enumerate(result.photo_urls):
            if Path(local_path).exists():
                photo = Photo(
                    lead_id=lead.id,
                    photo_url='',  # No URL - already downloaded
                    local_path=local_path,
                    photo_type='general',
                    is_primary=(i == 0)
                )
                photo_repo.create(photo)

        # Mark lead as enriched
        lead_repo.mark_enriched(lead.id)
        lead.is_enriched = True

        return enriched, False

    except Exception as e:
        # Scrape failed - skip this lead for now but don't auto-ignore
        print(f"[Scrape error] {lead.business_name}: {e}")
        return None, False  # Not ignored, just skipped


class DemoBufferManager:
    """Manager for demo pre-generation workers."""

    def __init__(
        self,
        db: DatabaseConnection,
        business_type: str,
        builder: DemoBuilder,
        target_size: int = 10,
        photos_dir: Path = None,
        num_workers: int = 5,
        stripe_client=None,
        sort_ascending: bool = False
    ):
        self.db = db
        self.business_type = business_type
        self.builder = builder
        self.target_size = target_size
        self.photos_dir = photos_dir
        self.num_workers = num_workers
        self.stripe_client = stripe_client
        self.sort_ascending = sort_ascending

        self._worker_threads: list[threading.Thread] = []
        self._stop_event: Optional[threading.Event] = None

    def start(self) -> None:
        """Start the pre-generation workers."""
        if self._worker_threads and any(t.is_alive() for t in self._worker_threads):
            return

        self._stop_event = threading.Event()
        self._worker_threads = []

        for i in range(self.num_workers):
            thread = threading.Thread(
                target=self._start_worker_delayed,
                args=(i, i * 2),  # 2 second stagger between each worker
                daemon=True,
                name=f"demo-pregen-{self.business_type}-{i}"
            )
            self._worker_threads.append(thread)
            thread.start()

    def _start_worker_delayed(self, worker_id: int, delay: float):
        """Start a worker after a delay (non-blocking stagger)."""
        if delay > 0 and not self._stop_event.wait(delay):
            pass  # Wait completed, wasn't stopped

        if not self._stop_event.is_set():
            demo_buffer_worker(
                db=self.db,
                business_type=self.business_type,
                builder=self.builder,
                target_size=self.target_size,
                stop_event=self._stop_event,
                photos_dir=self.photos_dir,
                worker_id=worker_id,
                num_workers=self.num_workers,
                stripe_client=self.stripe_client,
                sort_ascending=self.sort_ascending,
            )

    def stop(self, timeout: float = 5.0) -> None:
        """Stop all workers."""
        if self._stop_event:
            self._stop_event.set()

        for thread in self._worker_threads:
            thread.join(timeout=timeout)

        self._worker_threads = []

    def is_running(self) -> bool:
        """Check if any worker is running."""
        return any(t.is_alive() for t in self._worker_threads) if self._worker_threads else False
