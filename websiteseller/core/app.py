"""Main application controller for WebsiteSeller."""

from typing import Optional, List
import logging
import sys
import subprocess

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

        # Main menu
        self.main_menu = MainMenu(self.config, self.db, self.setup_manager)
        self.main_menu.set_callbacks(
            start_selling=self._start_selling,
            view_follow_ups=self._view_follow_ups,
            check_imports=self._check_imports,
            clear_import_history=self._clear_import_history,
            clear_demos=self._clear_demos,
            start_variant_workers=self._start_variant_workers_if_needed,
            stop_variant_workers=self._stop_variant_workers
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
                photos_dir=self.config.photos_dir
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
        sales_mode = SalesMode(
            self.db,
            bt,
            auto_reject_ignore_count=self.config.auto_reject_ignore_count,
            demo_service=demo_service,
            hosting_service=self.hosting_service,
            builder=builder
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

    def _start_variant_workers_if_needed(self):
        """Start variant workers only if there are pending jobs."""
        # DISABLED: Variant generation paused for testing rotation functionality
        # queue_repo = VariantGenerationQueueRepository(self.db)
        # pending = queue_repo.get_pending_count()
        # if pending > 0 and not self.variant_generator.is_running:
        #     self.variant_generator.start()
        pass

    def _stop_variant_workers(self):
        """Stop variant workers and kill any running Claude subprocesses."""
        if self.variant_generator.is_running:
            self.variant_generator.stop()

        # Kill any tracked Claude processes
        manager = get_process_manager()
        manager.kill_all(timeout=5.0)

    def run(self):
        """Run the application."""
        import shutil

        try:
            # Start hosting server
            self.hosting_service.ensure_running()

            # Reset incomplete variants from previous session (crash recovery)
            queue_repo = VariantGenerationQueueRepository(self.db)
            reset_count = queue_repo.reset_stale_jobs()
            if reset_count > 0:
                self.console.print(f"[dim]Reset {reset_count} incomplete variant job(s) from previous session[/dim]")

            # NOTE: Variant workers are NOT started automatically.
            # The main menu will check for pending jobs and ask the user.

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

        # Kill any tracked Claude processes (to save credits)
        process_manager = get_process_manager()
        killed_count = process_manager.kill_all(timeout=5.0)
        if killed_count > 0:
            self.console.print(f"[yellow]Killed {killed_count} lingering Claude process(es) to save credits[/yellow]")

        # Also check for untracked Claude processes (Windows-specific)
        if sys.platform == 'win32':
            try:
                result = subprocess.run(
                    'tasklist /FI "IMAGENAME eq claude.exe" /NH',
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                if result.returncode == 0 and 'claude.exe' in result.stdout:
                    self.console.print(f"[red]Warning: Found untracked Claude processes! Killing them...[/red]")
                    subprocess.run('taskkill /F /IM claude.exe', shell=True, capture_output=True, timeout=5)
                    self.console.print(f"[yellow]Killed untracked Claude processes to save credits[/yellow]")
            except Exception:
                pass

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
