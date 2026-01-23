"""Main application controller for WebsiteSeller."""

from typing import Optional, List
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
    VariantGenerationQueueRepository, SetupStatusRepository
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
            is_variant_generation_running=self._is_variant_generation_running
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
            ['stripe', 'listen', '--forward-to', forward_url],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1
        )

        # Wait for webhook secret in output (with timeout)
        webhook_secret = None
        start_time = time.time()
        timeout = 15  # seconds

        def read_output():
            nonlocal webhook_secret
            for line in iter(self._stripe_listen_process.stdout.readline, ''):
                # Look for the webhook secret line
                match = re.search(r'whsec_[a-zA-Z0-9]+', line)
                if match:
                    webhook_secret = match.group(0)
                    break
                # Check for ready message
                if 'Ready!' in line:
                    break
                if time.time() - start_time > timeout:
                    break

        reader_thread = threading.Thread(target=read_output, daemon=True)
        reader_thread.start()
        reader_thread.join(timeout=timeout)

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
            api_key = stripe_config.get('api_key')
            webhook_port = stripe_config.get('webhook_port', 5050)

            if not api_key or api_key == 'sk_test_your_stripe_api_key_here':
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
            builder = DemoBuilder(
                templates_dir=self.config.templates_dir,
                output_dir=self.config.demos_dir,
                demo_base_url=self.config.demo_base_url,
                business_type=business_type
            )
            self._buffer_managers[business_type] = DemoBufferManager(
                db=self.db,
                business_type=business_type,
                builder=builder,
                target_size=self.config.demo_buffer_size,
                photos_dir=self.config.photos_dir,
                stripe_client=self.stripe_client,
                on_demo_created=self._create_auto_deploy_callback()
            )
        return self._buffer_managers[business_type]

    def _get_demo_service(self, business_type: str) -> DemoService:
        """Get demo service for a business type."""
        builder = DemoBuilder(
            templates_dir=self.config.templates_dir,
            output_dir=self.config.demos_dir,
            demo_base_url=self.config.demo_base_url,
            business_type=business_type
        )

        # Always create the auto-deploy callback - it checks config dynamically
        on_demo_created = self._create_auto_deploy_callback()

        return DemoService(
            demo_repo=DemoRepository(self.db, business_type),
            lead_repo=LeadRepository(self.db, business_type),
            photo_repo=PhotoRepository(self.db, business_type),
            variant_repo=TemplateVariantRepository(self.db, business_type),
            builder=builder,
            enriched_repo=EnrichedDataRepository(self.db, business_type),
            photos_dir=self.config.photos_dir,
            business_type=business_type,
            on_demo_created=on_demo_created
        )

    def _create_auto_deploy_callback(self):
        """Create a callback function for auto-deploying to Cloudflare.

        Uses trailing-edge debounce: waits for 5 seconds of inactivity before deploying.
        This ensures all rapid changes (like during rotation) are captured in one deploy.
        """
        import threading
        import time
        from ..deploy.cloudflare import CloudflareDeployer, mark_deploy_complete

        # Shared state for debouncing
        state_lock = threading.Lock()
        last_trigger_time = [0]  # When the last trigger occurred
        deploy_scheduled = [False]  # Whether a deploy is already scheduled
        DEBOUNCE_SECONDS = 5  # Wait for 5 seconds of quiet before deploying

        def auto_deploy_callback(demo):
            # Check config dynamically each time - allows toggling without restart
            if not self.config.cloudflare_auto_deploy:
                return
            if not self.config.cloudflare_project:
                return

            current_time = time.time()

            with state_lock:
                last_trigger_time[0] = current_time

                # If a deploy is already scheduled, just update the trigger time
                if deploy_scheduled[0]:
                    logger.debug("Auto-deploy: activity detected, resetting timer")
                    return

                deploy_scheduled[0] = True

            # Start a background thread that waits for quiet period then deploys
            def wait_and_deploy():
                while True:
                    time.sleep(DEBOUNCE_SECONDS)

                    with state_lock:
                        # Check if there's been new activity
                        time_since_last = time.time() - last_trigger_time[0]
                        if time_since_last < DEBOUNCE_SECONDS:
                            # More activity happened, keep waiting
                            continue

                        # Quiet period reached, clear the flag and proceed
                        deploy_scheduled[0] = False

                    # Do the actual deploy
                    logger.info("Auto-deploy: quiet period reached, deploying...")
                    deployer = CloudflareDeployer(
                        project_name=self.config.cloudflare_project,
                        output_dir=self.config.demos_dir
                    )
                    result = deployer.deploy()
                    if result.success:
                        logger.info(f"Auto-deployed to Cloudflare: {result.url}")
                        # Mark deploy complete so UI knows URLs are now live
                        mark_deploy_complete()
                    else:
                        logger.warning(f"Auto-deploy failed: {result.message}")
                    break

            thread = threading.Thread(target=wait_and_deploy, daemon=True)
            thread.start()

        return auto_deploy_callback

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
            if Confirm.ask(f"Import [cyan]{pf.filename}[/cyan] ({pf.row_count} leads) into [yellow]{bt.display_name}[/yellow]?"):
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
        builder = DemoBuilder(
            templates_dir=self.config.templates_dir,
            output_dir=self.config.demos_dir,
            demo_base_url=self.config.demo_base_url,
            business_type=bt.name
        )

        # Launch sales mode
        discord_config = self.config.get('discord') or {}
        sales_mode = SalesMode(
            self.db,
            bt,
            auto_reject_ignore_count=self.config.auto_reject_ignore_count,
            demo_service=demo_service,
            hosting_service=self.hosting_service,
            builder=builder,
            variant_generator=self.variant_generator,
            discord_webhook_url=discord_config.get('webhook_url'),
            config=self.config
        )
        sales_mode.run()

    def _view_follow_ups(self):
        """Launch follow-up mode for current business type."""
        follow_up_mode = FollowUpMode(
            self.db,
            self.current_business_type,
            hosting_service=self.hosting_service
        )
        follow_up_mode.run()

    def _check_imports(self):
        """Check for new CSV files and prompt to import."""
        pending_files = self._check_for_new_imports()
        if pending_files:
            self._prompt_for_imports(pending_files)
        else:
            self.console.print("\n[green]No new CSV files found in leads/ folder.[/green]")

    def _clear_import_history(self, business_type: str):
        """Clear import history for a business type so files can be re-imported."""
        self.import_tracker.clear_history_for_business_type(business_type)

    def _clear_demos(self, business_type: str):
        """Clear all demos, photos, and enriched data for a business type."""
        import shutil
        demo_repo = DemoRepository(self.db, business_type)
        photo_repo = PhotoRepository(self.db, business_type)
        enriched_repo = EnrichedDataRepository(self.db, business_type)

        # Get all demos to find their output folders
        demos = demo_repo.get_all()
        for demo in demos:
            if demo.output_folder:
                demo_path = self.config.demos_dir / demo.output_folder
                if demo_path.exists():
                    try:
                        shutil.rmtree(demo_path)
                    except Exception:
                        pass  # Ignore errors deleting files

        # Delete all related records from database (order matters for foreign keys)
        demo_repo.delete_all()
        photo_repo.delete_all()
        enriched_repo.delete_all()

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

            total_changes = results['registered'] + results['removed'] + results['queue_cancelled'] + results.get('incomplete_queued', 0)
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
                self.console.print(f"[dim]{bt.display_name}: {', '.join(parts)}[/dim]")

    def _ensure_minimum_variants_for_all_types(self, min_count: int = 10):
        """Ensure all business types have at least min_count available variants."""
        import re

        queue_repo = VariantGenerationQueueRepository(self.db)
        business_types = self.bt_repo.get_all()

        for bt in business_types:
            # Count available variants
            available = self.db.fetchone(f"""
                SELECT COUNT(*) as count FROM template_variants_{bt.name}
                WHERE status = 'available'
            """)
            available_count = available['count'] if available else 0

            # Early skip if we already have enough available
            if available_count >= min_count:
                continue

            # Count pending and in_progress jobs already in queue
            pending_count = queue_repo.get_pending_count(bt.name)
            in_progress_count = queue_repo.get_in_progress_count_for_type(bt.name)

            # Total = available + pending + in_progress
            total_expected = available_count + pending_count + in_progress_count

            if total_expected < min_count:
                needed = min_count - total_expected
                self.console.print(f"[yellow]{bt.display_name}: Only {available_count}/10 variants ({pending_count} pending). Queuing {needed} new variant(s)...[/yellow]")

                # Get max variant number from both DB and queue
                all_variants = self.db.fetchall(f"""
                    SELECT variant_name FROM template_variants_{bt.name}
                """)
                queued_variants = self.db.fetchall("""
                    SELECT variant_name FROM variant_generation_queue
                    WHERE business_type = ?
                """, (bt.name,))

                # Extract numbers and find max
                max_num = 0
                for v in list(all_variants) + list(queued_variants):
                    match = re.search(r'variant_(\d+)', v['variant_name'])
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

        # Clean up incomplete variants (in-progress when we exit)
        queue_repo = VariantGenerationQueueRepository(self.db)
        in_progress_jobs = queue_repo.get_in_progress_jobs()
        for job in in_progress_jobs:
            # Delete the variant folder if it exists
            variant_dir = self.config.templates_dir / job.business_type / job.variant_name
            if variant_dir.exists():
                for attempt in range(3):
                    try:
                        shutil.rmtree(variant_dir)
                        break
                    except Exception:
                        if attempt < 2:
                            time.sleep(0.5)
            # Delete the job from queue
            queue_repo.delete_job(job.id)

        # Stop hosting server
        self.hosting_service.stop()

        # Close database
        self.db.close()


def create_app(config_path: Optional[str] = None) -> Application:
    """Factory function to create application instance."""
    return Application(config_path)
