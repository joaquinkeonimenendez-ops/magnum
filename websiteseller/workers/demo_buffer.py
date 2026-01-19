"""Background worker for pre-generating demos for upcoming leads."""

import threading
from pathlib import Path
from typing import Optional

from ..database.connection import DatabaseConnection
from ..database.repository import DemoRepository, LeadRepository, TemplateVariantRepository, PhotoRepository, EnrichedDataRepository
from ..database.models import Photo, EnrichedData
from ..demos.builder import DemoBuilder
from ..enrichment.scraper import GoogleMapsScraper, scrape_lead_sync


def demo_buffer_worker(
    db: DatabaseConnection,
    business_type: str,
    builder: DemoBuilder,
    target_size: int,
    stop_event: threading.Event,
    photos_dir: Path = None,
    check_interval: float = 5.0,
    worker_id: int = 0,
    num_workers: int = 1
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
    """
    demo_repo = DemoRepository(db, business_type)
    lead_repo = LeadRepository(db, business_type)
    variant_repo = TemplateVariantRepository(db, business_type)
    photo_repo = PhotoRepository(db, business_type)
    enriched_repo = EnrichedDataRepository(db, business_type)

    while not stop_event.is_set():
        try:
            # Check how many pending leads need demos (only top N in queue)
            leads_without_demos = lead_repo.get_pending_without_demos(buffer_size=target_size)

            # If buffer is full (no leads need demos), wait and check again
            if not leads_without_demos:
                stop_event.wait(timeout=check_interval)
                continue

            # Each worker picks a different lead based on its ID to work in parallel
            lead_index = worker_id % len(leads_without_demos)
            lead = leads_without_demos[lead_index]

            # Double-check lead doesn't already have a demo
            existing = demo_repo.get_by_lead(lead.id)
            if existing:
                continue

            # Get template variant
            variant = variant_repo.get_least_used()
            if not variant:
                stop_event.wait(timeout=check_interval)
                continue

            # Enrich lead if possible (scrape Google Maps for photos)
            enriched = None
            if photos_dir and lead.google_maps_url and not lead.is_enriched:
                enriched, was_ignored = _enrich_lead(
                    lead, photos_dir, business_type,
                    lead_repo, photo_repo, enriched_repo
                )
                if was_ignored:
                    continue  # Skip this lead, it was auto-ignored

            # Get photos for the lead (may have been added by enrichment)
            photos = photo_repo.get_by_lead(lead.id)

            # Build demo with lead's actual data
            try:
                demo = builder.build_demo(lead, variant, photos, enriched)
                demo_id = demo_repo.create(demo)
                lead_repo.update_demo(lead.id, demo_id, demo.local_url)
                variant_repo.mark_used(variant.id)
            except Exception as e:
                # Handle duplicate key error gracefully (race condition)
                if "UNIQUE constraint" not in str(e):
                    pass  # Silently skip errors

        except:
            pass

        # Short pause between generating demos to stay responsive
        stop_event.wait(timeout=0.5)


def _enrich_lead(lead, photos_dir, business_type, lead_repo, photo_repo, enriched_repo):
    """Enrich a lead by scraping Google Maps for photos and data.
    Returns (enriched_data, was_ignored) tuple.
    """
    try:
        result = scrape_lead_sync(
            maps_url=lead.google_maps_url,
            lead_id=lead.id,
            photos_dir=photos_dir,
            business_type=business_type
        )

        if not result.success:
            # Mark lead as ignored and skip it
            lead_repo.mark_ignored(lead.id, notes="Scrape failed")
            print(f"Failed to scrape {lead.business_name}, auto-ignored")
            return None, True  # Return ignored flag

        # Save enriched data
        enriched = EnrichedData(
            lead_id=lead.id,
            hours_json=result.hours,
            website=result.website,
            description=result.description,
            categories=result.categories,
            photo_count=len(result.photo_urls)
        )
        enriched_repo.create_or_update(enriched)

        # Download and save photos
        scraper = GoogleMapsScraper(photos_dir, business_type)
        for i, photo_url in enumerate(result.photo_urls):
            local_path = scraper.download_photo(photo_url, lead.id, i)
            if local_path:
                photo = Photo(
                    lead_id=lead.id,
                    photo_url=photo_url,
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
        # Mark lead as ignored on any error
        lead_repo.mark_ignored(lead.id, notes="Scrape failed")
        print(f"Failed to scrape {lead.business_name}, auto-ignored")
        return None, True


class DemoBufferManager:
    """Manager for demo pre-generation workers."""

    def __init__(
        self,
        db: DatabaseConnection,
        business_type: str,
        builder: DemoBuilder,
        target_size: int = 10,
        photos_dir: Path = None,
        num_workers: int = 3
    ):
        self.db = db
        self.business_type = business_type
        self.builder = builder
        self.target_size = target_size
        self.photos_dir = photos_dir
        self.num_workers = num_workers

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
                target=demo_buffer_worker,
                kwargs={
                    'db': self.db,
                    'business_type': self.business_type,
                    'builder': self.builder,
                    'target_size': self.target_size,
                    'stop_event': self._stop_event,
                    'photos_dir': self.photos_dir,
                    'worker_id': i,
                    'num_workers': self.num_workers,
                },
                daemon=True,
                name=f"demo-pregen-{self.business_type}-{i}"
            )
            self._worker_threads.append(thread)
            thread.start()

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
