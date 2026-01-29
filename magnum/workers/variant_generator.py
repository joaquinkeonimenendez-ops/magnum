"""Variant generation worker threads for AI-powered template creation."""

import threading
import time
import logging
from typing import Optional, Dict
from pathlib import Path

from ..database.connection import DatabaseConnection
from ..database.repository import (
    VariantGenerationQueueRepository,
    SetupStatusRepository,
    TemplateVariantRepository,
)
from ..database.models import TemplateVariant, VariantStatus
from ..agents.claude_runner import generate_variant

logger = logging.getLogger(__name__)


def _safe_rmtree(variant_dir: Path, variant_name: str, queue_repo, job_id: int, max_retries: int = 3) -> bool:
    """
    Safely remove a variant directory with retries for Windows file locking issues.

    Returns True if successful, False if failed (job will be marked as failed).
    """
    import shutil

    for attempt in range(max_retries):
        try:
            shutil.rmtree(variant_dir)
            return True
        except PermissionError as e:
            if attempt < max_retries - 1:
                logger.warning(f"Folder {variant_name} locked, retrying in 2s (attempt {attempt + 1}/{max_retries})")
                time.sleep(2)
            else:
                logger.error(f"Cannot delete {variant_name} folder after {max_retries} attempts: {e}")
                queue_repo.fail_job(job_id, f"Folder locked by another process: {e}", max_attempts=1)
                return False
        except Exception as e:
            logger.error(f"Error deleting {variant_name} folder: {e}")
            queue_repo.fail_job(job_id, f"Error deleting folder: {e}", max_attempts=1)
            return False
    return False


def variant_generation_worker(
    db: DatabaseConnection,
    templates_dir: Path,
    worker_id: int,
    stop_event: threading.Event,
    business_type: str,
    poll_interval: float = 5.0,
):
    """
    Background worker that claims and processes variant generation jobs.

    Args:
        db: Database connection
        templates_dir: Base directory for templates
        worker_id: Unique identifier for this worker
        stop_event: Event to signal worker shutdown
        business_type: Only process jobs for this business type
        poll_interval: Seconds between polling for jobs
    """
    queue_repo = VariantGenerationQueueRepository(db)
    setup_repo = SetupStatusRepository(db)

    while not stop_event.is_set():
        job = None
        try:
            # Try to claim a job for this business type only
            job = queue_repo.claim_job(business_type=business_type)

            if job:
                # Get master template path
                setup_status = setup_repo.get_or_create(job.business_type)

                if not setup_status.master_template_path:
                    queue_repo.fail_job(job.id, "Master template not found in database")
                    continue

                master_dir = Path(setup_status.master_template_path)
                if not master_dir.exists():
                    queue_repo.fail_job(job.id, f"Master template directory does not exist: {master_dir}")
                    continue

                # Check if variant already exists and is valid
                variant_dir = templates_dir / job.business_type / job.variant_name
                variant_repo = TemplateVariantRepository(db, job.business_type)
                existing_variant = variant_repo.get_by_name(job.variant_name)

                # Check if variant folder exists and is complete
                completed_file = variant_dir / "completed.txt"
                index_file = variant_dir / "index.html"
                is_complete_on_disk = variant_dir.exists() and index_file.exists() and completed_file.exists()

                if existing_variant and is_complete_on_disk:
                    # Already registered in DB AND complete on disk - just complete the job
                    logger.info(f"Variant {job.variant_name} already registered and complete, skipping generation")
                    queue_repo.complete_job(job.id)
                    continue

                # If registered but incomplete on disk, keep DB entry and regenerate
                if existing_variant and not is_complete_on_disk:
                    logger.warning(f"Variant {job.variant_name} registered but incomplete on disk, regenerating in place")

                # Check if variant folder exists but is incomplete
                if variant_dir.exists():
                    if index_file.exists() and completed_file.exists():
                        # Folder is complete - validate and register it
                        from ..agents.claude_runner import validate_template
                        is_valid, errors = validate_template(variant_dir)
                        if is_valid:
                            logger.info(f"Variant {job.variant_name} exists on disk, registering without regenerating")

                            # Inject variant comment at top of index.html if not present
                            if index_file.exists():
                                html_content = index_file.read_text(encoding='utf-8')
                                variant_comment = f"<!-- VARIANT: {job.variant_name} -->\n"
                                if not html_content.startswith("<!-- VARIANT:"):
                                    index_file.write_text(variant_comment + html_content, encoding='utf-8')

                            # Ensure guidance files exist (AGENTS.md and CLAUDE.md)
                            from ..agents.claude_runner import get_agents_md_content
                            guidance_content = get_agents_md_content(job.business_type)
                            agents_md = variant_dir / "AGENTS.md"
                            claude_md = variant_dir / "CLAUDE.md"
                            if not agents_md.exists():
                                agents_md.write_text(guidance_content, encoding='utf-8')
                                logger.info(f"Created AGENTS.md for {job.variant_name}")
                            if not claude_md.exists():
                                claude_md.write_text(guidance_content, encoding='utf-8')
                                logger.info(f"Created CLAUDE.md for {job.variant_name}")

                            relative_path = f"{job.business_type}/{job.variant_name}"
                            variant = TemplateVariant(
                                variant_name=job.variant_name,
                                folder_path=relative_path,
                                status=VariantStatus.AVAILABLE,
                            )
                            variant_repo.create(variant)
                            variant_repo.reassign_queue_positions()
                            setup_repo.increment_variants_completed(job.business_type)
                            queue_repo.complete_job(job.id)
                            continue
                        else:
                            # Invalid template on disk - delete and regenerate
                            logger.warning(f"Variant {job.variant_name} on disk is invalid ({errors}), regenerating")
                            if not _safe_rmtree(variant_dir, job.variant_name, queue_repo, job.id):
                                continue
                    else:
                        # Incomplete variant (no completed.txt) - delete and regenerate
                        logger.warning(f"Variant {job.variant_name} incomplete (missing completed.txt), regenerating")
                        if not _safe_rmtree(variant_dir, job.variant_name, queue_repo, job.id):
                            continue

                # Generate the variant
                success, variant_path, message = generate_variant(
                    business_type=job.business_type,
                    master_dir=master_dir,
                    output_dir=templates_dir,
                    variant_name=job.variant_name,
                )

                if success:
                    try:
                        # Inject variant comment at top of index.html for debugging
                        index_file = variant_path / "index.html"
                        if index_file.exists():
                            html_content = index_file.read_text(encoding='utf-8')
                            variant_comment = f"<!-- VARIANT: {job.variant_name} -->\n"
                            if not html_content.startswith("<!-- VARIANT:"):
                                index_file.write_text(variant_comment + html_content, encoding='utf-8')

                        # Register variant in database
                        variant_repo = TemplateVariantRepository(db, job.business_type)
                        # folder_path should be relative to templates_dir (e.g., "plumber/variant_11")
                        relative_path = f"{job.business_type}/{job.variant_name}"
                        variant = TemplateVariant(
                            variant_name=job.variant_name,
                            folder_path=relative_path,
                            status=VariantStatus.AVAILABLE,
                        )
                        variant_repo.create(variant)

                        # Reassign queue positions to ensure proper ordering
                        variant_repo.reassign_queue_positions()

                        # Update setup progress
                        setup_repo.increment_variants_completed(job.business_type)

                        # Mark job as complete
                        queue_repo.complete_job(job.id)

                        logger.info(f"Successfully registered {job.variant_name} and updated queue positions")
                    except Exception as e:
                        logger.error(f"Failed to register variant {job.variant_name} in database: {e}")
                        queue_repo.fail_job(job.id, f"Database registration failed: {e}", max_attempts=1)
                else:
                    # Job failed - no retries, fail immediately
                    queue_repo.fail_job(job.id, message, max_attempts=1)
                    logger.error(f"Variant generation failed: {job.variant_name}. Error: {message}")

            else:
                # No jobs available, wait before polling again
                stop_event.wait(poll_interval)

        except Exception as e:
            logger.exception(f"Worker {worker_id} error: {e}")
            # If we had claimed a job, mark it as failed - no retries
            if job:
                queue_repo.fail_job(job.id, f"Worker exception: {str(e)}", max_attempts=1)
                logger.error(f"Variant generation failed: {job.variant_name}. Error: Worker exception - {str(e)}")
            stop_event.wait(poll_interval)


class VariantGeneratorManager:
    """Manages multiple variant generation worker threads."""

    DEFAULT_WORKER_COUNT = 10
    STAGGER_DELAY = 2.0  # Seconds between worker startups

    def __init__(
        self,
        db: DatabaseConnection,
        templates_dir: Path,
        worker_count: int = DEFAULT_WORKER_COUNT,
    ):
        self.db = db
        self.templates_dir = templates_dir
        self.worker_count = worker_count
        self._workers: Dict[int, threading.Thread] = {}
        self._stop_event = threading.Event()
        self._running = False
        self._lock = threading.Lock()
        self._current_business_type: Optional[str] = None

    def start(self, business_type: str):
        """Start the worker threads with staggered startup for a specific business type."""
        with self._lock:
            if self._running:
                # If already running for a different business type, stop first
                if self._current_business_type != business_type:
                    self._stop_internal()
                else:
                    return  # Already running for this business type

            self._stop_event.clear()
            self._running = True
            self._current_business_type = business_type

            # Start workers with staggered timing
            for i in range(self.worker_count):
                thread = threading.Thread(
                    target=self._start_worker_delayed,
                    args=(i, i * self.STAGGER_DELAY),
                    daemon=True,
                    name=f"VariantGenerator-{i}",
                )
                thread.start()
                self._workers[i] = thread

            logger.info(
                f"VariantGeneratorManager started with {self.worker_count} workers for {business_type}"
            )

    def _start_worker_delayed(self, worker_id: int, delay: float):
        """Start a worker after a delay."""
        if delay > 0 and not self._stop_event.wait(delay):
            pass  # Wait completed, wasn't stopped

        if not self._stop_event.is_set():
            variant_generation_worker(
                db=self.db,
                templates_dir=self.templates_dir,
                worker_id=worker_id,
                stop_event=self._stop_event,
                business_type=self._current_business_type,
            )

    def _stop_internal(self, timeout: float = 10.0):
        """Internal stop - must be called with lock held."""
        if not self._running:
            return

        logger.info("Stopping VariantGeneratorManager...")
        self._stop_event.set()

        # Wait for all workers to finish
        for worker_id, thread in self._workers.items():
            thread.join(timeout=timeout / max(self.worker_count, 1))
            if thread.is_alive():
                logger.warning(f"Worker {worker_id} did not stop in time")

        self._workers.clear()
        self._running = False
        self._current_business_type = None
        logger.info("VariantGeneratorManager stopped")

    def stop(self, timeout: float = 10.0):
        """Stop all worker threads."""
        with self._lock:
            self._stop_internal(timeout)

    @property
    def is_running(self) -> bool:
        """Check if the manager is running."""
        return self._running

    def get_status(self) -> dict:
        """Get status information about the workers."""
        queue_repo = VariantGenerationQueueRepository(self.db)
        return {
            "running": self._running,
            "worker_count": len(self._workers),
            "pending_jobs": queue_repo.get_pending_count(),
            "in_progress_jobs": queue_repo.get_in_progress_count(),
        }
