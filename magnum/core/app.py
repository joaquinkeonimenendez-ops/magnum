"""Main application controller for Magnum."""

from typing import Optional, List
from pathlib import Path
import logging
import sys
import subprocess
import re
import threading
import time

from rich.console import Console
from rich.prompt import Prompt, Confirm
from rich.table import Table
from rich import box

from .config import Config
from .setup import BusinessTypeSetup
from ..database.connection import DatabaseConnection
from ..database.schema import SchemaManager
from ..database.repository import (
    BusinessTypeRepository, LeadRepository, DemoRepository,
    TemplateVariantRepository, PhotoRepository, EnrichedDataRepository,
    VariantGenerationQueueRepository, SetupStatusRepository, DemoSlugRepository
)
from ..database.models import BusinessType
from ..ui.main_menu import MainMenu
from ..ui.sales_mode import SalesMode, FollowUpMode
from ..templates.renderer import VariantManager
from ..demos.builder import DemoBuilder, DemoService
from ..demos.hosting import DemoHostingService
from ..workers.demo_buffer import DemoBufferManager
from ..workers.variant_generator import VariantGeneratorManager
from ..leads.import_tracker import ImportTracker, PendingImport
from ..leads.importer import CSVImporter, format_import_result
from ..agents.process_manager import get_process_manager
from ..payments import StripePaymentClient, StripeWebhookServer, WebhookProcessor

logger = logging.getLogger(__name__)


class Application:
    """Main application controller."""

    def __init__(self, config_path: Optional[str] = None):
        self.console = Console()

        # Initialize configuration
        self.config = Config(config_path)
        self.config.ensure_directories()

        # Initialize database
        self.db = DatabaseConnection(self.config.db_path)

        # Initialize schema
        self.schema = SchemaManager(self.db)
        self.schema.initialize()

        # Business type repository
        self.bt_repo = BusinessTypeRepository(self.db)

        # Import tracker
        self.import_tracker = ImportTracker(self.db, self.config.leads_dir)

        # Demo hosting server
        self.hosting_service = DemoHostingService(
            self.config.demos_dir,
            port=8000
        )

        # Buffer managers (per business type)
        self._buffer_managers = {}

        # Variant generator manager
        self.variant_generator = VariantGeneratorManager(
            db=self.db,
            templates_dir=self.config.templates_dir,
        )

        # Business type setup manager
        self.setup_manager = BusinessTypeSetup(
            db=self.db,
            templates_dir=self.config.templates_dir,
        )

        # Stripe payment integration (if configured)
        self.stripe_client = None
        self.webhook_server = None
        self._stripe_listen_process = None
        self._init_stripe()

        # Main menu
        self.main_menu = MainMenu(self.config, self.db, self.setup_manager)
        self.main_menu.set_callbacks(
            start_selling=self._start_selling,
            view_follow_ups=self._view_follow_ups,
            check_imports=self._check_imports,
            clear_import_history=self._clear_import_history,
            clear_demos=self._clear_demos,
            start_variant_workers=self._start_variant_workers_if_needed,
            stop_variant_workers=self._stop_variant_workers,
            is_variant_generation_running=self._is_variant_generation_running,
            stop_buffer_workers=self._stop_buffer_workers
        )

        # Initialize template variants from filesystem
        self._init_template_variants()

    @property
    def current_business_type(self) -> BusinessType:
        """Get the current business type."""
        return self.main_menu.current_business_type

    def _init_template_variants(self):
        """Initialize template variants from filesystem for all business types."""
        business_types = self.bt_repo.get_all()
        for bt in business_types:
            variant_manager = VariantManager(self.config.templates_dir, bt.name)
            variant_repo = TemplateVariantRepository(self.db, bt.name)
            count = variant_manager.ensure_variants_in_db(variant_repo)
            if count > 0:
                logger.info(f"Registered {count} template variants for {bt.name}")

            # Reassign queue positions sorted by variant number
            variant_repo.reassign_queue_positions()

    def _start_stripe_cli(self, webhook_port: int) -> Optional[str]:
        """
        Start stripe listen CLI and return the webhook secret.

        Returns:
            The webhook secret from stripe listen, or None if failed
        """
        try:
            # Check if stripe CLI is available
            result = subprocess.run(
                ['stripe', '--version'],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=5
            )
            if result.returncode != 0:
                logger.warning("Stripe CLI not found - webhook forwarding disabled")
                return None
        except (subprocess.TimeoutExpired, FileNotFoundError):
            logger.warning("Stripe CLI not available")
            return None

        # Start stripe listen in background
        forward_url = f"http://localhost:{webhook_port}/webhook"
        self._stripe_listen_process = subprocess.Popen(
            ['stripe', 'listen', '--forward-to', forward_url, '--live'],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            bufsize=1
        )

        # Wait for webhook secret in output (with timeout)
        webhook_secret = None
        secret_found = threading.Event()
        start_time = time.time()
        timeout = 15  # seconds

        def read_output():
            nonlocal webhook_secret
            try:
                for line in iter(self._stripe_listen_process.stdout.readline, ''):
                    if not line:
                        break
                    # Look for the webhook secret line (before we have it)
                    if not secret_found.is_set():
                        match = re.search(r'whsec_[a-zA-Z0-9]+', line)
                        if match:
                            webhook_secret = match.group(0)
                            secret_found.set()
                        # Check for ready message
                        elif 'Ready!' in line:
                            secret_found.set()
                    # Keep reading to drain the pipe buffer (prevents CLI from blocking)
            except Exception:
                pass  # Process terminated

        # Start reader thread - runs for lifetime of process to drain stdout
        reader_thread = threading.Thread(target=read_output, daemon=True)
        reader_thread.start()

        # Wait for secret with timeout
        secret_found.wait(timeout=timeout)

        if webhook_secret:
            self.console.print(f"[green]Stripe CLI started[/green] [dim](webhook secret: {webhook_secret[:20]}...)[/dim]")
            return webhook_secret
        else:
            self.console.print("[yellow]Stripe CLI started but couldn't get webhook secret[/yellow]")
            return None

    def _stop_stripe_cli(self):
        """Stop the stripe listen process."""
        if self._stripe_listen_process:
            try:
                self._stripe_listen_process.terminate()
                self._stripe_listen_process.wait(timeout=3)
            except:
                try:
                    self._stripe_listen_process.kill()
                except:
                    pass
            self._stripe_listen_process = None

    def _init_stripe(self):
        """Initialize Stripe payment client and webhook server if configured."""
        try:
            stripe_config = self.config.get('stripe', {})
            api_key = stripe_config.get('api_key') or self.config.get('stripe_api_key')
            webhook_port = stripe_config.get('webhook_port', 5050)

            if not api_key or api_key in ('sk_test_your_stripe_api_key_here', 'sk_test_your_key_here'):
                logger.info("Stripe not configured - payment features disabled")
                return

            # Initialize Stripe client
            self.stripe_client = StripePaymentClient(api_key)
            logger.info("Stripe payment client initialized")

            # Start Stripe CLI and get webhook secret automatically
            webhook_secret = self._start_stripe_cli(webhook_port)

            if not webhook_secret:
                # Fall back to config if CLI didn't work
                webhook_secret = stripe_config.get('webhook_secret')
                if not webhook_secret or webhook_secret == 'whsec_your_webhook_secret_here':
                    logger.warning("No webhook secret available - real-time payment tracking disabled")
                    return

            # Initialize webhook server
            # We'll create processor callback that updates all business types
            def on_webhook_event(event_data):
                # Try to process webhook for current business type
                try:
                    # Get business type from event metadata or use current
                    business_type = event_data.get('metadata', {}).get('business_type')
                    if not business_type:
                        business_type = self.config.current_business_type

                    processor = WebhookProcessor(self.db, business_type)
                    processor.process_webhook_event(event_data)
                except Exception as e:
                    logger.error(f"Error processing webhook event: {e}")

            self.webhook_server = StripeWebhookServer(
                webhook_secret=webhook_secret,
                port=webhook_port,
                on_webhook_event=on_webhook_event
            )
            logger.info(f"Stripe webhook server initialized on port {webhook_port}")

        except Exception as e:
            logger.error(f"Failed to initialize Stripe: {e}")
            self.stripe_client = None
            self.webhook_server = None

    def _get_buffer_manager(self, business_type: str) -> DemoBufferManager:
        """Get or create buffer manager for a business type."""
        if business_type not in self._buffer_managers:
            slug_repo = DemoSlugRepository(self.db)
            builder = DemoBuilder(
                templates_dir=self.config.templates_dir,
                output_dir=self.config.demos_dir,
                demo_base_url=self.config.demo_base_url,
                business_type=business_type,
                slug_repo=slug_repo
            )
            sort_ascending = self.config.get(f'sort_ascending_{business_type}', False)
            self._buffer_managers[business_type] = DemoBufferManager(
                db=self.db,
                business_type=business_type,
                builder=builder,
                target_size=self.config.demo_buffer_size,
                photos_dir=self.config.photos_dir,
                stripe_client=self.stripe_client,
                sort_ascending=sort_ascending
            )
        return self._buffer_managers[business_type]

    def _get_demo_service(self, business_type: str) -> DemoService:
        """Get demo service for a business type."""
        slug_repo = DemoSlugRepository(self.db)
        builder = DemoBuilder(
            templates_dir=self.config.templates_dir,
            output_dir=self.config.demos_dir,
            demo_base_url=self.config.demo_base_url,
            business_type=business_type,
            slug_repo=slug_repo
        )

        return DemoService(
            demo_repo=DemoRepository(self.db, business_type),
            lead_repo=LeadRepository(self.db, business_type),
            photo_repo=PhotoRepository(self.db, business_type),
            variant_repo=TemplateVariantRepository(self.db, business_type),
            builder=builder,
            enriched_repo=EnrichedDataRepository(self.db, business_type),
            photos_dir=self.config.photos_dir,
            business_type=business_type
        )

    def _check_for_new_imports(self) -> List[PendingImport]:
        """Check for new CSV files in leads folder."""
        return self.import_tracker.scan_for_new_files()

    def _prompt_for_imports(self, pending_files: List[PendingImport]) -> None:
        """Prompt user to import new CSV files."""
        self.console.print()
        self.console.print("[cyan]New CSV files detected in leads/ folder:[/cyan]")
        self.console.print()

        table = Table(box=box.ROUNDED)
        table.add_column("#", style="dim", width=4)
        table.add_column("Filename", style="cyan")
        table.add_column("Rows", justify="right")
        table.add_column("Size", justify="right")

        for i, pf in enumerate(pending_files, 1):
            size_kb = pf.size_bytes / 1024
            size_str = f"{size_kb:.1f} KB" if size_kb < 1024 else f"{size_kb/1024:.1f} MB"
            table.add_row(str(i), pf.filename, str(pf.row_count), size_str)

        self.console.print(table)
        self.console.print()

        # Get current business type for import
        bt = self.main_menu.current_business_type

        for pf in pending_files:
            if Confirm.ask(f"Import [cyan]{pf.filename}[/cyan] ({pf.row_count} leads) into [yellow]{bt.display_name}[/yellow]?", default=False):
                self._import_file(pf, bt.name)
            else:
                self.console.print(f"[dim]Skipped {pf.filename}[/dim]")

        Prompt.ask("Press Enter to continue")

    def _import_file(self, pending: PendingImport, business_type: str) -> None:
        """Import a single CSV file."""
        lead_repo = LeadRepository(self.db, business_type)
        importer = CSVImporter(lead_repo)

        self.console.print(f"[cyan]Importing {pending.filename}...[/cyan]")

        result = importer.import_file(str(pending.path))

        # Record the import
        self.import_tracker.record_import(
            filename=pending.filename,
            file_hash=pending.file_hash,
            business_type=business_type,
            rows_imported=result.imported,
            duplicates_skipped=result.duplicates_skipped
        )

        self.console.print(format_import_result(result))

        # DISABLED: Demo generation requires master template to exist first
        # if result.imported > 0:
        #     self.hosting_service.ensure_running()
        #     buffer_manager = self._get_buffer_manager(business_type)
        #     buffer_manager.start()
        #     self.console.print("[dim]Demo generation started in background...[/dim]")

    def _start_selling(self):
        """Launch sales mode for current business type."""
        bt = self.current_business_type

        # Ensure hosting server is running
        self.hosting_service.ensure_running()

        # Get demo service for this business type
        demo_service = self._get_demo_service(bt.name)

        # Start buffer worker if not running
        buffer_manager = self._get_buffer_manager(bt.name)
        buffer_manager.start()

        # Get builder for rotation system
        slug_repo = DemoSlugRepository(self.db)
        builder = DemoBuilder(
            templates_dir=self.config.templates_dir,
            output_dir=self.config.demos_dir,
            demo_base_url=self.config.demo_base_url,
            business_type=bt.name,
            slug_repo=slug_repo
        )

        # Launch sales mode
        discord_config = self.config.get('discord') or {}
        discord_webhook_url = discord_config.get('webhook_url') or self.config.get('discord_webhook_url')
        sales_mode = SalesMode(
            self.db,
            bt,
            auto_reject_ignore_count=self.config.auto_reject_ignore_count,
            demo_service=demo_service,
            hosting_service=self.hosting_service,
            builder=builder,
            variant_generator=self.variant_generator,
            discord_webhook_url=discord_webhook_url,
            config=self.config
        )
        sales_mode.run()

    def _view_follow_ups(self):
        """Launch follow-up mode for current business type."""
        follow_up_mode = FollowUpMode(
            self.db,
            self.current_business_type,
            hosting_service=self.hosting_service,
            discord_webhook_url=self.config.get('discord_webhook_url'),
            config=self.config
        )
        follow_up_mode.run()

    def _check_imports(self):
        """Check for new CSV files and prompt to import."""
        pending_files = self._check_for_new_imports()
        if pending_files:
            self._prompt_for_imports(pending_files)
        else:
            self.console.print("\n[green]No new CSV files found in leads/ folder.[/green]")
            Prompt.ask("Press Enter to continue")

    def _clear_import_history(self, business_type: str):
        """Clear import history for a business type so files can be re-imported."""
        self.import_tracker.clear_history_for_business_type(business_type)

    def _clear_demos(self, business_type: str):
        """Clear all demos, photos, and enriched data for a business type."""
        import shutil
        demo_repo = DemoRepository(self.db, business_type)
        photo_repo = PhotoRepository(self.db, business_type)
        enriched_repo = EnrichedDataRepository(self.db, business_type)
        slug_repo = DemoSlugRepository(self.db)

        # Get all demos to find their output folders
        demos = demo_repo.get_all()
        for demo in demos:
            if demo.output_folder:
                demo_path = Path(demo.output_folder)  # output_folder is already full path
                if demo_path.exists():
                    try:
                        shutil.rmtree(demo_path)
                    except Exception:
                        pass  # Ignore errors deleting files

        # Clear demo references and enrichment flag from leads (so they know demos are gone and can be re-enriched)
        leads_table = f"leads_{business_type}"
        self.db.execute(f"UPDATE {leads_table} SET demo_id = NULL, demo_url = NULL, is_enriched = 0")
        self.db.commit()

        # Delete all related records from database (order matters for foreign keys)
        demo_repo.delete_all()
        photo_repo.delete_all()
        enriched_repo.delete_all()

        # Clear slugs for this business type
        slug_repo.clear_for_business_type(business_type)

    def _stop_buffer_workers(self, business_type: str):
        """Stop buffer workers for a business type."""
        if business_type in self._buffer_managers:
            self._buffer_managers[business_type].stop()

    def _sync_variants_with_filesystem(self):
        """
        Sync variant database with filesystem for all business types.

        This handles crash recovery by:
        - Registering variant folders that exist but aren't in DB
        - Removing DB entries for variants whose folders don't exist
        - Cancelling queue jobs for variants that already exist
        """
        from .setup import BusinessTypeSetup

        business_types = self.bt_repo.get_all()

        for bt in business_types:
            variant_repo = TemplateVariantRepository(self.db, bt.name)
            results = variant_repo.sync_with_filesystem(self.config.templates_dir)

            total_changes = results['registered'] + results['removed'] + results['queue_cancelled'] + results.get('incomplete_queued', 0) + results.get('in_use_reset', 0)
            if total_changes > 0:
                parts = []
                if results['registered'] > 0:
                    parts.append(f"registered {results['registered']} orphaned")
                if results['removed'] > 0:
                    parts.append(f"removed {results['removed']} missing")
                if results['queue_cancelled'] > 0:
                    parts.append(f"cancelled {results['queue_cancelled']} duplicate jobs")
                if results.get('incomplete_queued', 0) > 0:
                    parts.append(f"queued {results['incomplete_queued']} incomplete for regen")
                if results.get('in_use_reset', 0) > 0:
                    parts.append(f"reset {results['in_use_reset']} stuck variants to available")
                self.console.print(f"[dim]{bt.display_name}: {', '.join(parts)}[/dim]")

    def _ensure_minimum_variants_for_all_types(self, min_count: int = 10):
        """Ensure all business types have at least min_count available variants."""
        import re

        queue_repo = VariantGenerationQueueRepository(self.db)
        business_types = self.bt_repo.get_all()

        for bt in business_types:
            # Count all non-retired variants (available + in_use)
            total = self.db.fetchone(f"""
                SELECT COUNT(*) as count FROM template_variants_{bt.name}
                WHERE status != 'retired'
            """)
            total_count = total['count'] if total else 0

            # Early skip if we already have enough variants
            if total_count >= min_count:
                continue

            available_count = total_count  # For display purposes

            # Count pending and in_progress jobs already in queue
            pending_count = queue_repo.get_pending_count(bt.name)
            in_progress_count = queue_repo.get_in_progress_count_for_type(bt.name)

            # Get queued variant names
            queued_variants_rows = self.db.fetchall("""
                SELECT variant_name FROM variant_generation_queue
                WHERE business_type = ? AND status IN ('pending', 'in_progress')
            """, (bt.name,))
            queued_variant_names = {row['variant_name'] for row in queued_variants_rows}

            # Get DB variant names
            all_variants = self.db.fetchall(f"""
                SELECT variant_name FROM template_variants_{bt.name}
            """)
            db_variant_names = {row['variant_name'] for row in all_variants}

            # Count incomplete variants on disk (not in DB, not queued)
            # These will be detected and queued for regeneration later
            templates_dir = self.config.templates_dir / bt.name
            incomplete_not_in_db = 0
            if templates_dir.exists():
                for item in templates_dir.iterdir():
                    if item.is_dir() and item.name.startswith("variant_") and not item.name.endswith("_retired"):
                        if item.name not in db_variant_names and item.name not in queued_variant_names:
                            has_completed = (item / "completed.txt").exists()
                            if not has_completed:
                                incomplete_not_in_db += 1

            # Total = existing + pending + in_progress + incomplete (that will be regenerated)
            total_expected = total_count + pending_count + in_progress_count + incomplete_not_in_db

            if total_expected < min_count:
                needed = min_count - total_expected
                self.console.print(f"[yellow]{bt.display_name}: Only {available_count}/10 variants ({pending_count} pending). Queuing {needed} new variant(s)...[/yellow]")

                # Extract numbers and find max
                max_num = 0
                for v in list(all_variants) + list(queued_variants_rows):
                    match = re.search(r'variant_(\d+)', v['variant_name'])
                    if match:
                        num = int(match.group(1))
                        max_num = max(max_num, num)

                # Also check disk folders
                if templates_dir.exists():
                    for item in templates_dir.iterdir():
                        if item.is_dir() and item.name.startswith("variant_"):
                            match = re.search(r'variant_(\d+)', item.name)
                            if match:
                                num = int(match.group(1))
                                max_num = max(max_num, num)

                # Queue the needed variants
                for i in range(needed):
                    next_num = max_num + 1 + i
                    variant_name = f"variant_{next_num}"
                    queue_repo.enqueue(
                        business_type=bt.name,
                        variant_name=variant_name,
                        style_index=0
                    )

    def _start_variant_workers_if_needed(self):
        """Start variant workers only if there are pending jobs for current business type."""
        bt = self.current_business_type
        if not bt:
            return

        queue_repo = VariantGenerationQueueRepository(self.db)
        pending = queue_repo.get_pending_count(bt.name)
        if pending > 0:
            # start() handles the case where it's already running for this business type
            self.variant_generator.start(bt.name)

    def _stop_variant_workers(self):
        """Stop variant workers and kill any running Claude subprocesses."""
        if self.variant_generator.is_running:
            self.variant_generator.stop()

        # Kill any tracked Claude processes
        manager = get_process_manager()
        manager.kill_all(timeout=5.0)

    def _is_variant_generation_running(self) -> bool:
        """Check if variant generation workers are running."""
        return self.variant_generator.is_running

    def _kill_orphan_claude_processes(self):
        """Kill any orphan Claude processes from previous sessions."""
        if sys.platform != 'win32':
            return

        try:
            # Find all claude.exe processes
            result = subprocess.run(
                'tasklist /FI "IMAGENAME eq claude.exe" /FO CSV /NH',
                shell=True,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=10
            )

            if 'claude.exe' in result.stdout:
                # Count processes
                lines = [l for l in result.stdout.strip().split('\n') if 'claude.exe' in l.lower()]
                if lines:
                    self.console.print(f"[yellow]Found {len(lines)} orphan Claude process(es) from previous session, killing...[/yellow]")
                    subprocess.run(
                        'taskkill /F /IM claude.exe /T',
                        shell=True,
                        capture_output=True,
                        encoding='utf-8',
                        errors='replace',
                        timeout=30
                    )
                    self.console.print("[green]Orphan processes killed.[/green]")
        except Exception as e:
            logger.debug(f"Error checking for orphan processes: {e}")

    def run(self):
        """Run the application."""
        import shutil

        try:
            # Start hosting server
            self.hosting_service.ensure_running()

            # Start Stripe webhook server if configured
            if self.webhook_server:
                self.webhook_server.start()
                self.console.print("[dim]Stripe webhook server started[/dim]")

            # Reset incomplete variants from previous session (crash recovery)
            queue_repo = VariantGenerationQueueRepository(self.db)
            reset_count = queue_repo.reset_stale_jobs()
            if reset_count > 0:
                self.console.print(f"[dim]Reset {reset_count} incomplete variant job(s) from previous session[/dim]")

            # Sync database with filesystem for each business type
            self._sync_variants_with_filesystem()

            # Ensure we have minimum 10 variants for each business type
            self._ensure_minimum_variants_for_all_types()

            # NOTE: Variant workers will start automatically when:
            # 1. User selects "Manage variants" menu option
            # 2. A sale is made in sales mode and variant is retired

            # NOTE: Auto-checking for new leads disabled - use menu option instead.

            # Run main menu
            self.main_menu.run()
        finally:
            # Cleanup
            self._cleanup()

    def _cleanup(self):
        """Cleanup resources on exit."""
        import shutil
        import time

        # Stop all buffer managers
        for manager in self._buffer_managers.values():
            manager.stop()

        # Stop variant generator workers
        self.variant_generator.stop()

        # Stop Stripe webhook server and CLI
        if self.webhook_server:
            self.webhook_server.stop()
        self._stop_stripe_cli()

        # Kill any tracked Claude processes (to save credits)
        process_manager = get_process_manager()
        killed_count = process_manager.kill_all(timeout=5.0)
        if killed_count > 0:
            self.console.print(f"[yellow]Killed {killed_count} lingering Claude process(es) to save credits[/yellow]")

        time.sleep(0.5)  # Give processes time to release handles

        # Clear all queued jobs on exit - they'll be re-detected on next startup
        queue_repo = VariantGenerationQueueRepository(self.db)
        queue_repo.clear_all_jobs()

        # Stop hosting server
        self.hosting_service.stop()

        # Close database
        self.db.close()


def create_app(config_path: Optional[str] = None) -> Application:
    """Factory function to create application instance."""
    return Application(config_path)
