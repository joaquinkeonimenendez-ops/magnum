"""Main menu interface for Magnum."""

from pathlib import Path
from typing import Optional, Callable, List, TYPE_CHECKING
import subprocess
import os
import sys

from rich.console import Console
from rich.prompt import Prompt, Confirm
from rich.panel import Panel
from rich.table import Table
from rich import box
import questionary

from ..core.config import Config
from ..database.connection import DatabaseConnection
from ..database.schema import SchemaManager
from ..database.repository import LeadRepository, BusinessTypeRepository, DemoRepository, PhotoRepository, DemoSlugRepository, EnrichedDataRepository
from ..database.models import BusinessType, LeadStatus
from .components import create_header, clear_screen, create_stats_table
from ..utils import open_in_browser

if TYPE_CHECKING:
    from ..core.setup import BusinessTypeSetup


class MainMenu:
    """Interactive main menu for the application."""

    def __init__(
        self,
        config: Config,
        db: DatabaseConnection,
        setup_manager: Optional['BusinessTypeSetup'] = None
    ):
        self.config = config
        self.db = db
        self.console = Console()
        self.schema = SchemaManager(db)
        self.bt_repo = BusinessTypeRepository(db)
        self.setup_manager = setup_manager
        self._current_business_type: Optional[BusinessType] = None
        self._spawned_processes: List[subprocess.Popen] = []

        # Callbacks for menu actions
        self._start_selling_callback: Optional[Callable] = None
        self._view_follow_ups_callback: Optional[Callable] = None
        self._check_imports_callback: Optional[Callable] = None
        self._clear_import_history_callback: Optional[Callable] = None
        self._clear_demos_callback: Optional[Callable] = None
        self._start_variant_workers_callback: Optional[Callable] = None
        self._stop_variant_workers_callback: Optional[Callable] = None
        self._is_variant_generation_running_callback: Optional[Callable] = None
        self._stop_buffer_workers_callback: Optional[Callable] = None

    def set_callbacks(
        self,
        start_selling: Callable = None,
        view_follow_ups: Callable = None,
        check_imports: Callable = None,
        clear_import_history: Callable = None,
        clear_demos: Callable = None,
        start_variant_workers: Callable = None,
        stop_variant_workers: Callable = None,
        is_variant_generation_running: Callable = None,
        stop_buffer_workers: Callable = None
    ):
        """Set callback functions for menu actions."""
        self._start_selling_callback = start_selling
        self._view_follow_ups_callback = view_follow_ups
        self._check_imports_callback = check_imports
        self._clear_import_history_callback = clear_import_history
        self._clear_demos_callback = clear_demos
        self._start_variant_workers_callback = start_variant_workers
        self._stop_variant_workers_callback = stop_variant_workers
        self._is_variant_generation_running_callback = is_variant_generation_running
        self._stop_buffer_workers_callback = stop_buffer_workers

    @property
    def current_business_type(self) -> Optional[BusinessType]:
        """Get the current business type."""
        if not self._current_business_type:
            bt = self.bt_repo.get_by_name(self.config.current_business_type)
            if not bt:
                # Try to get any business type
                all_types = self.bt_repo.get_all()
                if all_types:
                    bt = all_types[0]
            self._current_business_type = bt
        return self._current_business_type

    def _get_stats(self) -> dict:
        """Get stats for current business type."""
        if not self.current_business_type:
            return {'total': 0, 'new': 0, 'sold': 0, 'ignored': 0, 'follow_up': 0, 'rejected': 0}
        return self.bt_repo.get_stats(self.current_business_type.name)

    def _show_header(self):
        """Display the application header."""
        bt_name = self.current_business_type.display_name if self.current_business_type else "No Business Type"
        header = create_header(bt_name)
        self.console.print(header)
        self.console.print()

    def _show_menu_options(self, selected: int = 0):
        """Display the main menu options with highlight."""
        table = Table(show_header=False, box=None, padding=(0, 1))
        table.add_column("Key", width=5)
        table.add_column("Action")

        # Check if master template exists
        bt = self.current_business_type
        master_exists = False
        if bt:
            master_dir = self.config.templates_dir / bt.name / "_master"
            master_exists = (master_dir / "index.html").exists()

        template_option = "Manage master template"

        # Webserver deploy option (Cloudflare or other)
        cf_option = "Deploy to webserver"

        variant_option = "Manage variants"

        options = [
            "Start selling",
            "Generate leads",
            "Import leads",
            "Qualify leads",
            "View follow-ups",
            "View sold websites",
            template_option,
            variant_option,
            cf_option,
            "Switch business type",
            "Clear data from business type",
        ]
        for i, opt in enumerate(options):
            key_label = str(i + 1)

            if i == selected:
                table.add_row(f"[black on bright_cyan]\\[{key_label}][/black on bright_cyan]", f"[black on bright_cyan]{opt}[/black on bright_cyan]")
            else:
                table.add_row(f"[cyan]\\[{key_label}][/cyan]", f"{opt}")

        self.console.print(table)

    def show(self, selected: int = 0):
        """Display the main menu and return."""
        clear_screen(self.console)
        self._show_header()
        self._show_stats()
        self._show_menu_options(selected)

    def _show_stats(self):
        """Display stats for current business type."""
        stats = self._get_stats()
        if stats.get('total', 0) == 0:
            self.console.print("[dim]No leads yet. Drop a CSV file into the [cyan]leads/[/cyan] folder and use [cyan][3] Import leads[/cyan].[/dim]")
            self.console.print()
        self.console.print(create_stats_table(stats))
        self.console.print()

    def _flush_input(self):
        """Flush any buffered keyboard input."""
        try:
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getch()
        except ImportError:
            pass

    def handle_input(self, choice: str) -> None:
        """Handle menu input."""
        if choice == '1':
            self._start_selling()
        elif choice == '2':
            self._generate_leads()
        elif choice == '3':
            self._check_imports()
        elif choice == '4':
            self._qualify_leads()
        elif choice == '5':
            self._view_follow_ups()
        elif choice == '6':
            self._view_sold()
        elif choice == '7':
            self._edit_master_template()
        elif choice == '8':
            self._manage_variants()
        elif choice == '9':
            self._deploy_cloudflare()
        elif choice == '10':
            self._switch_business_type()
        elif choice == '11':
            self._clear_data()

    def _generate_leads(self):
        """Launch the lead scraper in a new terminal window."""
        scraper_path = Path(__file__).parent.parent.parent / "scraper.py"
        if not scraper_path.exists():
            self.console.print("[yellow]scraper.py not found in repo root.[/yellow]")
            return

        try:
            cmd = f'cmd /c start "Lead Scraper" cmd /k ""{sys.executable}" "{scraper_path}""'
            subprocess.Popen(cmd, shell=True, cwd=str(scraper_path.parent))
            self.console.print("[green]Opened lead scraper in a new terminal window.[/green]")
        except Exception as e:
            self.console.print(f"[red]Failed to launch scraper: {e}[/red]")

    def _start_selling(self):
        """Start sales mode."""
        from ..database.repository import VariantGenerationQueueRepository
        from ..database.models import GenerationStatus

        bt = self.current_business_type
        queue_repo = VariantGenerationQueueRepository(self.db)

        # Do not auto-queue incomplete variants on startup.

        # Start workers if there are any pending jobs (new or existing)
        pending_count = queue_repo.get_pending_count(bt.name)
        if pending_count > 0 and self._start_variant_workers_callback:
            self._start_variant_workers_callback()
            self.console.print(f"[cyan]Started variant generation ({pending_count} pending).[/cyan]")

        # Check if setup is ready (has enough variants)
        if self.setup_manager:
            min_variants = 10
            current_count = self.setup_manager.get_variant_count(bt.name)
            has_enough = self.setup_manager.has_enough_variants(bt.name, min_variants)

            if not has_enough:
                pending_jobs = queue_repo.db.fetchone("""
                    SELECT COUNT(*) as count FROM variant_generation_queue
                    WHERE business_type = ? AND status IN ('pending', 'in_progress')
                """, (bt.name,))
                pending_count = pending_jobs['count'] if pending_jobs else 0

                # Show warning about not having enough variants
                if pending_count > 0:
                    self.console.print(f"[yellow]Warning: Only {current_count}/{min_variants} variants available ({pending_count} generating...).[/yellow]")
                else:
                    self.console.print(f"[yellow]Warning: Only {current_count}/{min_variants} variants available.[/yellow]")

                self.console.print("[yellow]With fewer than 10 variants, rotation may not work as expected.[/yellow]")

                # Ask if they want to proceed anyway
                if not Confirm.ask("Would you like to proceed anyway?", default=False):
                    return

        if self._start_selling_callback:
            self._start_selling_callback()
        else:
            self.console.print("[yellow]Sales mode not configured.[/yellow]")

    def _view_follow_ups(self):
        """View follow-up leads."""
        if self._view_follow_ups_callback:
            self._view_follow_ups_callback()
        else:
            clear_screen(self.console)
            self._show_header()

            lead_repo = LeadRepository(self.db, self.current_business_type.name)
            follow_ups = lead_repo.get_follow_ups_due()

            if not follow_ups:
                self.console.print("[green]No follow-ups due today![/green]")
            else:
                from .components import create_follow_up_table
                self.console.print(create_follow_up_table(follow_ups))

            Prompt.ask("Press Enter to continue")

    def _view_sold(self):
        """View sold websites - Action Required or Deployed."""
        lead_repo = LeadRepository(self.db, self.current_business_type.name)

        options = ["Action Required", "Deployed"]
        selected = 0

        while True:
            # Get counts for display
            action_required = lead_repo.get_sold_action_required()
            deployed = lead_repo.get_sold_completed()
            counts = [len(action_required), len(deployed)]

            clear_screen(self.console)
            self._show_header()

            self.console.print(Panel("Sold Websites", box=box.ROUNDED))
            self.console.print()

            # Build menu table
            table = Table(show_header=False, box=None, padding=(0, 1))
            table.add_column("Key", width=5)
            table.add_column("Category", width=20)
            table.add_column("Count", width=10)

            colors = ["yellow", "green"]
            for i, (opt, count) in enumerate(zip(options, counts)):
                if i == selected:
                    table.add_row(
                        f"[black on bright_cyan]\\[{i+1}][/black on bright_cyan]",
                        f"[black on bright_cyan]{opt}[/black on bright_cyan]",
                        f"[black on bright_cyan]{count}[/black on bright_cyan]"
                    )
                else:
                    table.add_row(f"[{colors[i]}]\\[{i+1}][/{colors[i]}]", f"[{colors[i]}]{opt}[/{colors[i]}]", f"[dim]{count}[/dim]")

            self.console.print(table)
            self.console.print()
            self.console.print("[dim]↑/↓ to move, Enter to select, Esc to go back[/dim]")

            key = self._get_keypress()

            if key == 'escape':
                return
            elif key == 'up':
                selected = (selected - 1) % 2
            elif key == 'down':
                selected = (selected + 1) % 2
            elif key in ('1', '2'):
                selected = int(key) - 1
            elif key == 'enter':
                self._show_sold_category(lead_repo, selected, action_required if selected == 0 else deployed)

    def _show_sold_category(self, lead_repo, category: int, leads: list):
        """Show a specific sold category (0=Action Required, 1=Deployed)."""
        selected = 0

        while True:
            # Refresh leads list
            if category == 0:
                leads = lead_repo.get_sold_action_required()
            else:
                leads = lead_repo.get_sold_completed()

            clear_screen(self.console)
            self._show_header()

            if category == 0:
                self.console.print(Panel("[yellow]Action Required[/yellow]", box=box.ROUNDED))
            else:
                self.console.print(Panel("[green]Deployed[/green]", box=box.ROUNDED))
            self.console.print()

            if not leads:
                if category == 0:
                    self.console.print("[green]No sales pending setup![/green]")
                else:
                    self.console.print("[dim]No deployed sales yet.[/dim]")
                self.console.print()
                self.console.print("[dim]Press any key to go back[/dim]")
                self._get_keypress()
                return

            # Clamp selected index
            if selected >= len(leads):
                selected = len(leads) - 1

            # Build table with selection highlighting
            table = Table(box=box.ROUNDED)
            table.add_column("#", style="dim", width=4)
            table.add_column("Business", width=30)
            table.add_column("City", width=15)
            table.add_column("Subscription", width=12)
            table.add_column("Setup Fee", width=10)

            for i, lead in enumerate(leads):
                sub_status = lead.subscription_status or "N/A"
                setup_fee = "[green]Paid[/green]" if lead.setup_fee_paid else "[yellow]Pending[/yellow]"

                if i == selected and category == 0:
                    table.add_row(
                        f"[black on bright_cyan]{i+1}[/black on bright_cyan]",
                        f"[black on bright_cyan]{lead.business_name}[/black on bright_cyan]",
                        f"[black on bright_cyan]{lead.city or 'N/A'}[/black on bright_cyan]",
                        f"[black on bright_cyan]{sub_status}[/black on bright_cyan]",
                        f"[black on bright_cyan]{'Paid' if lead.setup_fee_paid else 'Pending'}[/black on bright_cyan]"
                    )
                else:
                    table.add_row(str(i+1), f"[green]{lead.business_name}[/green]", lead.city or "N/A", sub_status, setup_fee)

            self.console.print(table)
            self.console.print()

            if category == 0:
                # Action Required - can deploy
                self.console.print("[dim]↑/↓ to select, [green]\\[D][/green] Deploy, Esc to go back[/dim]")

                key = self._get_keypress()

                if key == 'escape':
                    return
                elif key == 'up':
                    selected = (selected - 1) % len(leads)
                elif key == 'down':
                    selected = (selected + 1) % len(leads)
                elif key == 'd' or key == 'enter':
                    lead = leads[selected]
                    confirm = Prompt.ask(f"\n[yellow]Deploy {lead.business_name}?[/yellow]", choices=["y", "n"], default="n")
                    if confirm == 'y':
                        lead_repo.mark_deployed(lead.id)
                        self.console.print(f"[green]Deployed![/green]")

                        # Open the demo folder in file explorer
                        demo_repo = DemoRepository(self.db, self.current_business_type.name)
                        demo = demo_repo.get_primary_for_lead(lead.id)
                        if demo and demo.output_folder:
                            import subprocess
                            import os
                            from pathlib import Path
                            demo_path = Path(demo.output_folder)  # output_folder is already full path
                            if demo_path.exists():
                                if os.name == 'nt':
                                    subprocess.Popen(['explorer', str(demo_path)])
                                else:
                                    subprocess.Popen(['xdg-open', str(demo_path)])
                                self.console.print(f"[dim]Opened folder: {demo_path}[/dim]")
                    else:
                        self.console.print(f"[dim]Cancelled[/dim]")
            else:
                # Deployed - just view
                self.console.print("[dim]Press any key to go back[/dim]")
                self._get_keypress()
                return

    def _check_imports(self):
        """Check for new CSV files to import."""
        self.console.print("[dim]If the scraper ended unexpectedly, your CSV may still be in [cyan]inProgressLeads/[/cyan]. Move it to [cyan]leads/[/cyan] to import.[/dim]")
        if self._check_imports_callback:
            self._check_imports_callback()
        else:
            self.console.print("[yellow]Import checking not configured.[/yellow]")

    def _qualify_leads(self):
        """Qualify leads by filtering on review count and rating, and set sort order."""
        bt = self.current_business_type
        if not bt:
            self.console.print("[yellow]No business type selected.[/yellow]")
            Prompt.ask("Press Enter to continue")
            return

        lead_repo = LeadRepository(self.db, bt.name)
        selected = 0
        options = [
            "Qualify by review count",
            "Qualify by star rating",
            "Qualify by website (Haiku check)",
            "Filter by business type (Haiku check) - deletes wrong types",
            "Change sort order",
            "Requalify all leads",
        ]

        self._flush_input()

        while True:
            clear_screen(self.console)
            self._show_header()

            # Get current stats
            total = lead_repo.count_total()
            qualified = lead_repo.count_active()
            unqualified = lead_repo.count_inactive()
            min_reviews, max_reviews = lead_repo.get_review_count_range()
            min_rating, max_rating = lead_repo.get_rating_range()

            # Get current sort preference from config
            sort_ascending = self.config.get(f'sort_ascending_{bt.name}', False)
            sort_label = "Lowest to Highest" if sort_ascending else "Highest to Lowest"

            # Get saved filter settings
            saved_min_reviews = self.config.get(f'qualify_min_reviews_{bt.name}')
            saved_max_reviews = self.config.get(f'qualify_max_reviews_{bt.name}')
            saved_min_rating = self.config.get(f'qualify_min_rating_{bt.name}')
            saved_max_rating = self.config.get(f'qualify_max_rating_{bt.name}')

            self.console.print(Panel("[bold cyan]Qualify Leads[/bold cyan]", box=box.ROUNDED))
            self.console.print()
            self.console.print(f"[green]Total leads:[/green] {total}")
            self.console.print(f"[cyan]Qualified:[/cyan] {qualified}  [dim]|[/dim]  [magenta]Unqualified:[/magenta] {unqualified}")
            self.console.print(f"[dim]Review count range:[/dim] {min_reviews} - {max_reviews}")
            self.console.print(f"[dim]Rating range:[/dim] {min_rating:.1f} - {max_rating:.1f}")
            self.console.print(f"[dim]Current sort order:[/dim] {sort_label}")
            self.console.print()

            # Show active filters
            has_filters = False
            if saved_min_reviews is not None or saved_max_reviews is not None:
                review_filter = f"{saved_min_reviews or 0} - {saved_max_reviews or '∞'}"
                self.console.print(f"[yellow]Active review filter:[/yellow] {review_filter}")
                has_filters = True
            if saved_min_rating is not None or saved_max_rating is not None:
                rating_filter = f"{saved_min_rating or 0.0:.1f} - {saved_max_rating or 5.0:.1f}"
                self.console.print(f"[yellow]Active rating filter:[/yellow] {rating_filter}")
                has_filters = True
            if has_filters:
                self.console.print()

            # Display options with highlighting
            table = Table(show_header=False, box=None, padding=(0, 1))
            table.add_column("Key", width=5)
            table.add_column("Action")

            for i, opt in enumerate(options):
                if i == selected:
                    table.add_row(f"[black on bright_cyan]\\[{i+1}][/black on bright_cyan]", f"[black on bright_cyan]{opt}[/black on bright_cyan]")
                else:
                    table.add_row(f"[cyan]\\[{i+1}][/cyan]", opt)

            self.console.print(table)
            self.console.print()
            self.console.print("[dim]↑/↓ select, 1-6 quick select, Enter confirm, Esc back[/dim]")

            choice = self._get_keypress()

            if choice == 'escape':
                return
            elif choice == 'up':
                selected = (selected - 1) % len(options)
            elif choice == 'down':
                selected = (selected + 1) % len(options)
            elif choice in ('1', '2', '3', '4', '5', '6'):
                selected = int(choice) - 1
            elif choice == 'enter':
                self._flush_input()
                if selected == 0:
                    self._filter_by_review_count(lead_repo, min_reviews, max_reviews)
                elif selected == 1:
                    self._filter_by_rating(lead_repo, min_rating, max_rating)
                elif selected == 2:
                    self._filter_by_website(lead_repo)
                elif selected == 3:
                    self._filter_by_business_type(lead_repo)
                elif selected == 4:
                    self._change_sort_order(bt.name)
                elif selected == 5:
                    if Confirm.ask("Are you sure you want to requalify all leads and clear filters?", default=False):
                        count = lead_repo.reactivate_all()
                        website_reset = lead_repo.reset_website_checked()
                        bt_reset = lead_repo.reset_business_type_checked()
                        self.config.set(f'qualify_min_reviews_{bt.name}', None)
                        self.config.set(f'qualify_max_reviews_{bt.name}', None)
                        self.config.set(f'qualify_min_rating_{bt.name}', None)
                        self.config.set(f'qualify_max_rating_{bt.name}', None)
                        self.config.save()
                        self.console.print(f"[green]Requalified {count} leads. Filters cleared. Website checks reset ({website_reset}). Business type checks reset ({bt_reset}).[/green]")
                        if bt_reset > 0:
                            self.console.print("[dim]Note: leads previously deleted by business type filter cannot be recovered.[/dim]")
                        Prompt.ask("Press Enter to continue")
                self._flush_input()

    def _preview_qualification(
        self,
        lead_repo: LeadRepository,
        min_reviews: int | None,
        max_reviews: int | None,
        min_rating: float | None,
        max_rating: float | None,
    ) -> tuple[int, int]:
        """Preview how many leads will be deactivated/reactivated with the given filters."""
        # Build qualify conditions
        conditions = []
        params = []

        if min_reviews is not None:
            conditions.append("review_count >= ?")
            params.append(min_reviews)
        if max_reviews is not None:
            conditions.append("review_count <= ?")
            params.append(max_reviews)
        if min_rating is not None:
            conditions.append("(rating IS NOT NULL AND rating >= ?)")
            params.append(min_rating)
        if max_rating is not None:
            conditions.append("(rating IS NULL OR rating <= ?)")
            params.append(max_rating)

        if not conditions:
            return (0, 0)

        qualify_where = " AND ".join(conditions)

        # Count leads that would be reactivated (currently inactive but pass all filters)
        reactivate = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {lead_repo.table}
            WHERE {qualify_where} AND is_active = 0
        """, tuple(params))
        reactivate_count = reactivate['count'] if reactivate else 0

        # Count leads that would be deactivated (currently active but fail filters)
        deactivate = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {lead_repo.table}
            WHERE NOT ({qualify_where}) AND is_active = 1
        """, tuple(params))
        deactivate_count = deactivate['count'] if deactivate else 0

        return (deactivate_count, reactivate_count)

    def _filter_by_review_count(self, lead_repo: LeadRepository, current_min: int, current_max: int):
        """Filter leads by review count range."""
        bt = self.current_business_type
        clear_screen(self.console)
        self._show_header()

        # Get saved settings or use data range as defaults
        saved_min = self.config.get(f'qualify_min_reviews_{bt.name}')
        saved_max = self.config.get(f'qualify_max_reviews_{bt.name}')
        default_min = saved_min if saved_min is not None else current_min
        default_max = saved_max if saved_max is not None else current_max

        self.console.print("[bold cyan]Filter by Review Count[/bold cyan]")
        self.console.print(f"[dim]Range in data: {current_min} - {current_max}[/dim]")
        if saved_min is not None or saved_max is not None:
            self.console.print(f"[yellow]Current filter: {saved_min or 0} - {saved_max or '∞'}[/yellow]")
        self.console.print()

        try:
            min_input = Prompt.ask("Minimum reviews", default=str(default_min))
            min_reviews = int(min_input)
        except ValueError:
            self.console.print("[red]Invalid number.[/red]")
            Prompt.ask("Press Enter to continue")
            return

        try:
            max_input = Prompt.ask("Maximum reviews", default=str(default_max))
            max_reviews = int(max_input)
        except ValueError:
            self.console.print("[red]Invalid number.[/red]")
            Prompt.ask("Press Enter to continue")
            return

        if min_reviews > max_reviews:
            self.console.print("[red]Minimum cannot be greater than maximum.[/red]")
            Prompt.ask("Press Enter to continue")
            return

        # Get the other filter values to apply both together
        saved_min_rating = self.config.get(f'qualify_min_rating_{bt.name}')
        saved_max_rating = self.config.get(f'qualify_max_rating_{bt.name}')

        # Preview changes with both filters applied
        deactivate_count, reactivate_count = self._preview_qualification(
            lead_repo, min_reviews, max_reviews, saved_min_rating, saved_max_rating
        )

        if deactivate_count == 0 and reactivate_count == 0:
            self.console.print("[green]No changes needed with this filter.[/green]")
            self.config.set(f'qualify_min_reviews_{bt.name}', min_reviews)
            self.config.set(f'qualify_max_reviews_{bt.name}', max_reviews)
            self.config.save()
            self.console.print(f"[dim]Filter saved: {min_reviews} - {max_reviews}[/dim]")
            Prompt.ask("Press Enter to continue")
            return

        self.console.print()
        if deactivate_count > 0:
            self.console.print(f"[yellow]Will unqualify {deactivate_count} leads.[/yellow]")
        if reactivate_count > 0:
            self.console.print(f"[green]Will requalify {reactivate_count} leads.[/green]")

        if Confirm.ask("Proceed?", default=False):
            deactivated, reactivated = lead_repo.apply_qualification_filters(
                min_reviews, max_reviews, saved_min_rating, saved_max_rating
            )
            self.config.set(f'qualify_min_reviews_{bt.name}', min_reviews)
            self.config.set(f'qualify_max_reviews_{bt.name}', max_reviews)
            self.config.save()
            self.console.print(f"[green]Unqualified {deactivated}, requalified {reactivated}. Filter saved.[/green]")
        else:
            self.console.print("[dim]Cancelled.[/dim]")
        Prompt.ask("Press Enter to continue")

    def _filter_by_rating(self, lead_repo: LeadRepository, current_min: float, current_max: float):
        """Filter leads by star rating range."""
        bt = self.current_business_type
        clear_screen(self.console)
        self._show_header()

        # Get saved settings or use data range as defaults
        saved_min = self.config.get(f'qualify_min_rating_{bt.name}')
        saved_max = self.config.get(f'qualify_max_rating_{bt.name}')
        default_min = saved_min if saved_min is not None else current_min
        default_max = saved_max if saved_max is not None else current_max

        self.console.print("[bold cyan]Filter by Star Rating[/bold cyan]")
        self.console.print(f"[dim]Range in data: {current_min:.1f} - {current_max:.1f}[/dim]")
        if saved_min is not None or saved_max is not None:
            self.console.print(f"[yellow]Current filter: {saved_min or 0.0:.1f} - {saved_max or 5.0:.1f}[/yellow]")
        self.console.print()

        try:
            min_input = Prompt.ask("Minimum rating (0.0 - 5.0)", default=f"{default_min:.1f}")
            min_rating = float(min_input)
        except ValueError:
            self.console.print("[red]Invalid number.[/red]")
            Prompt.ask("Press Enter to continue")
            return

        try:
            max_input = Prompt.ask("Maximum rating (0.0 - 5.0)", default=f"{default_max:.1f}")
            max_rating = float(max_input)
        except ValueError:
            self.console.print("[red]Invalid number.[/red]")
            Prompt.ask("Press Enter to continue")
            return

        if min_rating > max_rating:
            self.console.print("[red]Minimum cannot be greater than maximum.[/red]")
            Prompt.ask("Press Enter to continue")
            return

        if min_rating < 0 or max_rating > 5:
            self.console.print("[red]Ratings must be between 0.0 and 5.0.[/red]")
            Prompt.ask("Press Enter to continue")
            return

        # Get the other filter values to apply both together
        saved_min_reviews = self.config.get(f'qualify_min_reviews_{bt.name}')
        saved_max_reviews = self.config.get(f'qualify_max_reviews_{bt.name}')

        # Preview changes with both filters applied
        deactivate_count, reactivate_count = self._preview_qualification(
            lead_repo, saved_min_reviews, saved_max_reviews, min_rating, max_rating
        )

        if deactivate_count == 0 and reactivate_count == 0:
            self.console.print("[green]No changes needed with this filter.[/green]")
            self.config.set(f'qualify_min_rating_{bt.name}', min_rating)
            self.config.set(f'qualify_max_rating_{bt.name}', max_rating)
            self.config.save()
            self.console.print(f"[dim]Filter saved: {min_rating:.1f} - {max_rating:.1f}[/dim]")
            Prompt.ask("Press Enter to continue")
            return

        self.console.print()
        if deactivate_count > 0:
            self.console.print(f"[yellow]Will unqualify {deactivate_count} leads.[/yellow]")
        if reactivate_count > 0:
            self.console.print(f"[green]Will requalify {reactivate_count} leads.[/green]")

        if Confirm.ask("Proceed?", default=False):
            deactivated, reactivated = lead_repo.apply_qualification_filters(
                saved_min_reviews, saved_max_reviews, min_rating, max_rating
            )
            self.config.set(f'qualify_min_rating_{bt.name}', min_rating)
            self.config.set(f'qualify_max_rating_{bt.name}', max_rating)
            self.config.save()
            self.console.print(f"[green]Unqualified {deactivated}, requalified {reactivated}. Filter saved.[/green]")
        else:
            self.console.print("[dim]Cancelled.[/dim]")
        Prompt.ask("Press Enter to continue")

    def _filter_by_business_type(self, lead_repo: LeadRepository):
        """Run batched Haiku agents to verify leads belong to the current business type.

        Google Maps often includes related businesses (HVAC, electricians) in
        plumber results. This checks each lead and DELETES wrong types.
        Press Esc to cancel - progress is saved via business_type_checked flag.
        """
        import time
        import threading
        import concurrent.futures
        from magnum.enrichment.scraper import (
            check_business_type_batch,
            BUSINESS_TYPE_CHECK_BATCH_SIZE,
            BUSINESS_TYPE_CHECK_MAX_CONCURRENT,
        )

        clear_screen(self.console)
        self._show_header()

        bt = self.current_business_type
        display_type = bt.display_name

        # Get all pending qualified leads that haven't been checked yet
        all_leads = lead_repo.get_all_pending()
        leads = [l for l in all_leads if not l.business_type_checked]
        already_checked = len(all_leads) - len(leads)

        if not leads:
            if already_checked > 0:
                self.console.print(f"[green]All qualified leads have been checked ({already_checked} confirmed {display_type}).[/green]")
            else:
                self.console.print("[yellow]No qualified leads to check.[/yellow]")
            Prompt.ask("Press Enter to continue")
            return

        batch_size = BUSINESS_TYPE_CHECK_BATCH_SIZE
        num_batches = (len(leads) + batch_size - 1) // batch_size

        self.console.print(f"[dim]Found {len(leads)} unchecked qualified leads ({num_batches} batches of up to {batch_size}).[/dim]")
        if already_checked > 0:
            self.console.print(f"[dim]Skipping {already_checked} already confirmed as {display_type}.[/dim]")
        self.console.print()
        self.console.print(f"[yellow]This will run {BUSINESS_TYPE_CHECK_MAX_CONCURRENT} concurrent batched Haiku agents.[/yellow]")
        self.console.print(f"[red]Leads that aren't truly a {display_type} will be PERMANENTLY DELETED.[/red]")
        self.console.print()
        self.console.print(f"Check {len(leads)} leads? [dim]Enter = yes, Esc = back[/dim]")

        while True:
            key = self._get_keypress()
            if key == 'enter':
                break
            elif key == 'escape':
                return
            elif key in ('1', '2', '3', '4', '5', '6', '7', '8', '9'):
                break

        self._flush_input()

        self.console.print()
        self.console.print(f"[bold]Starting business type checks ({BUSINESS_TYPE_CHECK_MAX_CONCURRENT} concurrent, batches of {batch_size})...[/bold]")
        self.console.print("[dim]Press Esc to cancel - kills processes immediately, resume later.[/dim]")
        self.console.print()

        # Split leads into batches - all batches built upfront so deletes don't affect iteration
        batches = []
        for i in range(0, len(leads), batch_size):
            batch_leads = leads[i:i + batch_size]
            indexed = [(j + 1, l.business_name, l.city, l.phone) for j, l in enumerate(batch_leads)]
            batches.append((indexed, batch_leads))

        # Thread-safe state
        lock = threading.Lock()
        cancel_event = threading.Event()
        all_done = threading.Event()
        checked = [0]
        deleted = [0]
        batches_done = [0]
        total = len(leads)

        def _count_claude_processes() -> int:
            """Count running claude.exe processes."""
            try:
                result = subprocess.run(
                    ['tasklist', '/FI', 'IMAGENAME eq claude.exe', '/FO', 'CSV', '/NH'],
                    capture_output=True, text=True, encoding='utf-8',
                    errors='replace', timeout=2,
                )
                return len([l for l in result.stdout.strip().split('\n') if l and 'claude' in l.lower()])
            except Exception:
                return 0

        def process_batch(batch_data):
            """Run one batched CLI call and process results. Thread-safe."""
            indexed, original_leads = batch_data
            if cancel_event.is_set():
                return

            results = check_business_type_batch(indexed, bt.name, cancel_event)

            if cancel_event.is_set():
                return

            with lock:
                batches_done[0] += 1
                for j, lead in enumerate(original_leads):
                    idx = j + 1
                    if idx in results:
                        is_wrong_type, reason = results[idx]
                        checked[0] += 1
                        if is_wrong_type:
                            lead_repo._delete_by_id(lead.id)
                            deleted[0] += 1
                            reason_text = f"  [dim]({reason})[/dim]" if reason else ""
                            self.console.print(
                                f"  [red]✗[/red] {lead.business_name} "
                                f"[red]not a {display_type} - deleted[/red]"
                                f"{reason_text}  "
                                f"[dim]({checked[0]}/{total})[/dim]"
                            )
                        else:
                            lead_repo.mark_business_type_checked(lead.id)
                            self.console.print(
                                f"  [green]✓[/green] {lead.business_name} "
                                f"[green]confirmed {display_type}[/green]  "
                                f"[dim]({checked[0]}/{total})[/dim]"
                            )
                    else:
                        self.console.print(
                            f"  [yellow]?[/yellow] {lead.business_name} "
                            f"[yellow]no result - will retry later[/yellow]"
                        )
                agents = _count_claude_processes()
                pct = (checked[0] / total * 100) if total else 0
                self.console.print(
                    f"[dim]  batch {batches_done[0]}/{num_batches}  |  "
                    f"[cyan]agents: {agents}[/cyan]  |  "
                    f"checked: {checked[0]}/{total} ({pct:.0f}%)  |  "
                    f"deleted: {deleted[0]}[/dim]"
                )

        # Monitor Esc key
        def _esc_monitor():
            try:
                import ctypes
                VK_ESCAPE = 0x1B
                while not cancel_event.is_set() and not all_done.is_set():
                    if ctypes.windll.user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
                        cancel_event.set()
                        return
                    time.sleep(0.05)
            except Exception:
                pass

        esc_thread = threading.Thread(target=_esc_monitor, daemon=True)
        esc_thread.start()

        executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=BUSINESS_TYPE_CHECK_MAX_CONCURRENT
        )
        futures = [executor.submit(process_batch, b) for b in batches]

        remaining = set(futures)
        while remaining and not cancel_event.is_set():
            done, remaining = concurrent.futures.wait(remaining, timeout=0.5)

        all_done.set()

        if cancel_event.is_set():
            self.console.print()
            self.console.print(f"[yellow]Cancelling -- killing processes...[/yellow]")
            executor.shutdown(wait=False, cancel_futures=True)
            # Kill any running Claude processes
            try:
                subprocess.run(
                    'taskkill /F /IM claude.exe /T',
                    shell=True, capture_output=True, timeout=10,
                    encoding='utf-8', errors='replace',
                )
            except Exception:
                pass
            self.console.print(f"[yellow]Cancelled - checked {checked[0]}/{total}, deleted {deleted[0]}. Run again to resume.[/yellow]")
        else:
            executor.shutdown(wait=True)
            self.console.print()
            self.console.print(f"[green]Done! Checked {checked[0]}/{total}, deleted {deleted[0]} non-{display_type} leads.[/green]")

        self._flush_input()
        self.console.print("[dim]Press any key to continue...[/dim]")
        try:
            import msvcrt
            msvcrt.getch()
        except ImportError:
            input()

    def _filter_by_website(self, lead_repo: LeadRepository):
        """Run batched Haiku agents to check qualified leads for existing websites.

        Groups leads into batches and runs a single Haiku CLI per batch,
        with a few batches running concurrently. This avoids spawning
        hundreds of CLI processes that corrupt config files.
        Press Esc to cancel - progress is saved via website_checked flag.
        """
        import time
        import threading
        import concurrent.futures
        from magnum.enrichment.scraper import (
            check_websites_batch,
            WEBSITE_CHECK_BATCH_SIZE,
            WEBSITE_CHECK_MAX_CONCURRENT,
        )

        clear_screen(self.console)
        self._show_header()

        self.console.print("[bold cyan]Filter by Website (Haiku Check)[/bold cyan]")
        self.console.print()

        # Get all qualified leads, skip ones already checked
        all_leads = lead_repo.get_all_pending()
        leads = [l for l in all_leads if not l.website_checked]
        no_website, has_website = lead_repo.get_website_check_breakdown()
        scanned_total = no_website + has_website

        if not leads:
            if scanned_total > 0:
                self.console.print(f"[yellow]All leads have already been checked ({scanned_total} scanned).[/yellow]")
                self.console.print(f"  [green]✓ {no_website} no website[/green]  [red]✗ {has_website} had website[/red]")
                self.console.print("[dim]Use 'Requalify all leads' to reset and re-check.[/dim]")
            else:
                self.console.print("[yellow]No qualified leads to check.[/yellow]")
            Prompt.ask("Press Enter to continue")
            return

        batch_size = WEBSITE_CHECK_BATCH_SIZE
        num_batches = (len(leads) + batch_size - 1) // batch_size

        self.console.print(f"[dim]Found {len(leads)} unchecked qualified leads ({num_batches} batches of up to {batch_size}).[/dim]")
        if scanned_total > 0:
            self.console.print(f"[dim]Skipping {scanned_total} already scanned:  [green]✓ {no_website} no website[/green]  [red]✗ {has_website} had website[/red][/dim]")
        self.console.print()
        self.console.print(f"[yellow]This will run {WEBSITE_CHECK_MAX_CONCURRENT} concurrent batched Haiku agents.[/yellow]")
        self.console.print("[yellow]Leads with websites will be unqualified (hidden from sales queue).[/yellow]")
        self.console.print()

        # Use keypress-based confirm so Esc goes back to qualify menu
        self.console.print(f"Check {len(leads)} leads? [dim]Enter = yes, Esc = back[/dim]")
        while True:
            key = self._get_keypress()
            if key == 'escape':
                return
            if key == 'enter':
                break

        self._flush_input()

        self.console.print()
        self.console.print(f"[bold]Starting website checks ({WEBSITE_CHECK_MAX_CONCURRENT} concurrent, batches of {batch_size})...[/bold]")
        self.console.print("[dim]Press Esc to cancel - kills processes immediately, resume later.[/dim]")
        self.console.print()

        # Split leads into batches - each batch becomes one CLI call
        batches = []
        for i in range(0, len(leads), batch_size):
            batch_leads = leads[i:i + batch_size]
            indexed = [(j + 1, l.business_name, l.city, l.phone, l.address) for j, l in enumerate(batch_leads)]
            batches.append((indexed, batch_leads))

        # Thread-safe state
        lock = threading.Lock()
        cancel_event = threading.Event()
        all_done = threading.Event()
        checked = [0]
        disqualified = [0]
        batches_done = [0]
        total = len(leads)

        def _count_claude_processes() -> int:
            """Count running claude.exe processes."""
            try:
                result = subprocess.run(
                    ['tasklist', '/FI', 'IMAGENAME eq claude.exe', '/FO', 'CSV', '/NH'],
                    capture_output=True, text=True, encoding='utf-8',
                    errors='replace', timeout=2,
                )
                return len([l for l in result.stdout.strip().split('\n') if l and 'claude' in l.lower()])
            except Exception:
                return 0

        bt = self.current_business_type
        enriched_repo = EnrichedDataRepository(self.db, bt.name)

        def process_batch(batch_data):
            """Run one batched CLI call and process results. Thread-safe."""
            indexed, original_leads = batch_data
            if cancel_event.is_set():
                return

            results, search_results = check_websites_batch(indexed, cancel_event)

            if cancel_event.is_set():
                return

            with lock:
                batches_done[0] += 1
                for j, lead in enumerate(original_leads):
                    idx = j + 1
                    if idx in results:
                        has_website, url = results[idx]
                        checked[0] += 1
                        lead_repo.mark_website_checked(lead.id)

                        # Store top 3 search results for human review
                        if idx in search_results and search_results[idx]:
                            try:
                                enriched_repo.update_web_results(lead.id, search_results[idx])
                            except Exception:
                                pass  # Don't let DB errors kill the batch

                        lead_info = f"[dim]| {lead.city}[/dim]"
                        if lead.phone:
                            lead_info += f" [dim]| {lead.phone}[/dim]"

                        if has_website:
                            lead_repo.set_active(lead.id, False)
                            disqualified[0] += 1
                            url_text = f"  [dim]{url}[/dim]" if url else ""
                            self.console.print(
                                f"  [red]✗[/red] {lead.business_name} "
                                f"{lead_info}  "
                                f"[red]has website - disqualified[/red]"
                                f"{url_text}  "
                                f"[dim]({checked[0]}/{total})[/dim]"
                            )
                        else:
                            # Show top search result so user can spot-check
                            top_result = ""
                            if idx in search_results and search_results[idx]:
                                top_url = search_results[idx][0].get('url', '')
                                if top_url:
                                    top_result = f"  [dim]{top_url}[/dim]"
                            self.console.print(
                                f"  [green]✓[/green] {lead.business_name} "
                                f"{lead_info}  "
                                f"[green]no website - qualified[/green]"
                                f"{top_result}  "
                                f"[dim]({checked[0]}/{total})[/dim]"
                            )
                    else:
                        self.console.print(
                            f"  [yellow]?[/yellow] {lead.business_name} "
                            f"[yellow]no result - will retry later[/yellow]"
                        )
                agents = _count_claude_processes()
                pct = (checked[0] / total * 100) if total else 0
                self.console.print(
                    f"[dim]  batch {batches_done[0]}/{num_batches}  |  "
                    f"[cyan]agents: {agents}[/cyan]  |  "
                    f"checked: {checked[0]}/{total} ({pct:.0f}%)  |  "
                    f"disqualified: {disqualified[0]}[/dim]"
                )

        # Monitor Esc via Windows API in a daemon thread.
        # msvcrt.kbhit() is unreliable when Rich writes to the console,
        # so use GetAsyncKeyState which reads physical key state directly.
        def _esc_monitor():
            try:
                import ctypes
                VK_ESCAPE = 0x1B
                while not cancel_event.is_set() and not all_done.is_set():
                    if ctypes.windll.user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
                        cancel_event.set()
                        return
                    time.sleep(0.05)
            except Exception:
                pass

        esc_thread = threading.Thread(target=_esc_monitor, daemon=True)
        esc_thread.start()

        executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=WEBSITE_CHECK_MAX_CONCURRENT
        )
        futures = [executor.submit(process_batch, b) for b in batches]

        # Main thread waits for either all futures done or cancel.
        # Cancelled batches kill their Popen within 250ms and exit fast.
        remaining = set(futures)
        while remaining and not cancel_event.is_set():
            done, remaining = concurrent.futures.wait(remaining, timeout=0.5)

        all_done.set()  # stop esc monitor + status updater threads
        time.sleep(0.1)  # let status thread clear its line

        if cancel_event.is_set():
            self.console.print()
            self.console.print("[bold yellow]Cancelling -- killing processes...[/bold yellow]")
            concurrent.futures.wait(futures, timeout=5)
            executor.shutdown(wait=False)
            self.console.print(f"[bold]Cancelled[/bold] - checked {checked[0]}/{total}, disqualified {disqualified[0]}. Run again to resume.")
        else:
            executor.shutdown(wait=False)
            self.console.print()
            self.console.print(f"[bold]Done[/bold] - checked {checked[0]}, disqualified {disqualified[0]}.")

        # Wait for any keypress to continue -- don't use Prompt.ask/input()
        # because GetAsyncKeyState can leave stdin in a bad state.
        self._flush_input()
        self.console.print("[dim]Press any key to continue...[/dim]")
        try:
            import msvcrt
            msvcrt.getch()
        except ImportError:
            input()

    def _change_sort_order(self, business_type: str):
        """Change the sort order for priority score."""
        current = self.config.get(f'sort_ascending_{business_type}', False)
        selected = 1 if current else 0  # Start with current selection
        options = [
            ("Highest to Lowest", "default - best leads first"),
            ("Lowest to Highest", "worst leads first"),
        ]

        self._flush_input()

        while True:
            clear_screen(self.console)
            self._show_header()

            current_label = "Lowest to Highest" if current else "Highest to Lowest"

            self.console.print("[bold cyan]Change Sort Order[/bold cyan]")
            self.console.print(f"[dim]Current: {current_label}[/dim]")
            self.console.print()

            table = Table(show_header=False, box=None, padding=(0, 1))
            table.add_column("Key", width=5)
            table.add_column("Option")

            for i, (label, desc) in enumerate(options):
                if i == selected:
                    table.add_row(f"[black on bright_cyan]\\[{i+1}][/black on bright_cyan]", f"[black on bright_cyan]{label} ({desc})[/black on bright_cyan]")
                else:
                    table.add_row(f"[cyan]\\[{i+1}][/cyan]", f"{label} [dim]({desc})[/dim]")

            self.console.print(table)
            self.console.print()
            self.console.print("[dim]↑/↓ select, 1-2 quick select, Enter confirm, Esc back[/dim]")

            choice = self._get_keypress()

            if choice == 'escape':
                return
            elif choice == 'up':
                selected = (selected - 1) % len(options)
            elif choice == 'down':
                selected = (selected + 1) % len(options)
            elif choice in ('1', '2'):
                selected = int(choice) - 1
            elif choice == 'enter':
                new_ascending = (selected == 1)
                self.config.set(f'sort_ascending_{business_type}', new_ascending)
                self.config.save()
                new_label = "Lowest to Highest" if new_ascending else "Highest to Lowest"
                self.console.print(f"[green]Sort order set to: {new_label}[/green]")
                Prompt.ask("Press Enter to continue")
                return

    def _edit_master_template(self):
        """Edit or create the master template."""
        import subprocess

        bt = self.current_business_type
        master_dir = self.config.templates_dir / bt.name / "_master"
        index_exists = (master_dir / "index.html").exists() or (master_dir / "index.html.j2").exists()

        if not index_exists:
            # No template exists, ask user if they want to create one
            self.console.print("[yellow]No master template found.[/yellow]")
            self.console.print()
            if self.setup_manager:
                if Confirm.ask("Would you like to create a master template?", default=True):
                    self.console.print()
                    success = self.setup_manager.initialize_business_type(
                        business_type=bt.name,
                        console=self.console,
                    )
                    if not success:
                        self.console.print("[red]Template generation incomplete.[/red]")
                    Prompt.ask("Press Enter to continue")
            else:
                self.console.print("[yellow]Setup manager not configured.[/yellow]")
                Prompt.ask("Press Enter to continue")
            return

        # Template exists, show options menu
        options = [
            "View raw template",
            "View populated template",
            "Regenerate - create a new template",
            "Edit with Codex - make changes to template",
            "Edit with Claude - make changes to template",
            "Edit prompt - modify the generation prompt",
            "Leave note for variants - guidance for variant generation",
            "Delete template",
            "Confirm - save and continue",
        ]
        selected = 8  # Default to Confirm
        menu_size = len(options)

        while True:
            clear_screen(self.console)
            self._show_header()

            self.console.print(f"[green]Master template exists at:[/green] {master_dir}")
            self.console.print()
            self.console.print("[cyan]What would you like to do?[/cyan]")
            self.console.print()

            # Build menu table
            table = Table(show_header=False, box=None, padding=(0, 1))
            table.add_column("Key", width=5)
            table.add_column("Action")

            for i, opt in enumerate(options):
                num = i + 1
                if i == selected:
                    table.add_row(f"[black on bright_cyan]\\[{num}][/black on bright_cyan]", f"[black on bright_cyan]{opt}[/black on bright_cyan]")
                else:
                    table.add_row(f"[cyan]\\[{num}][/cyan]", f"{opt}")

            self.console.print(table)
            self.console.print()
            self.console.print("[dim]↑/↓ to move, Enter to select, Esc to cancel[/dim]")

            key = self._get_keypress()

            if key == 'escape':
                return
            elif key == 'up':
                selected = (selected - 1) % menu_size
            elif key == 'down':
                selected = (selected + 1) % menu_size
            elif key in ('1', '2', '3', '4', '5', '6', '7', '8', '9'):
                selected = int(key) - 1
            elif key == 'enter':
                if selected == 0:
                    # View raw template in browser
                    index_path = master_dir / "index.html"
                    if not index_path.exists():
                        index_path = master_dir / "index.html.j2"
                    if index_path.exists():
                        open_in_browser(f"file://{index_path}")
                        self.console.print("[dim]Opened template in browser.[/dim]")
                    continue
                elif selected == 1:
                    # View populated template with Keoni Design preview data
                    from ..templates.renderer import TemplateRenderer
                    from ..database.models import TemplateVariant
                    import shutil

                    # Import preview data
                    try:
                        from templates._preview_data.preview_data import get_preview_lead_data, ensure_placeholder_photos_exist, PHOTOS_DIR
                        ensure_placeholder_photos_exist()
                        preview_data = get_preview_lead_data()
                    except ImportError:
                        self.console.print("[red]Preview data not found. Please check templates/_preview_data/[/red]")
                        Prompt.ask("Press Enter to continue")
                        continue

                    # Create a temporary variant object pointing to master
                    temp_variant = TemplateVariant(
                        variant_name="_master",
                        folder_path=f"{bt.name}/_master",
                    )

                    # Render the template
                    renderer = TemplateRenderer(self.config.templates_dir)

                    # Create preview directory
                    preview_root = self.config.demos_dir / "_template_previews" / bt.name / "_master"
                    preview_root.mkdir(parents=True, exist_ok=True)

                    # Render with preview data
                    template_path = f"{temp_variant.folder_path}/index.html"
                    template = renderer.env.get_template(template_path)
                    html_content = template.render(**preview_data)

                    preview_file = preview_root / "index.html"
                    preview_file.write_text(html_content, encoding='utf-8')

                    # Copy placeholder photos
                    photos_dest = preview_root / "photos"
                    if photos_dest.exists():
                        shutil.rmtree(photos_dest)
                    shutil.copytree(PHOTOS_DIR, photos_dest)

                    # Create owner.txt for contact form
                    (preview_root / "owner.txt").write_text('joshfromkeonidesign@gmail.com', encoding='utf-8')

                    open_in_browser(f"file://{preview_file}")
                    self.console.print("[dim]Opened populated template preview (Keoni Design) in browser.[/dim]")
                    continue
                elif selected == 2:
                    # Regenerate - delete and recreate
                    if Confirm.ask("Delete existing template and regenerate?", default=False):
                        for f in master_dir.iterdir():
                            if f.is_file() and f.name != "PROMPT.txt":
                                f.unlink()
                        # Reset database status
                        from ..database.repository import SetupStatusRepository
                        setup_repo = SetupStatusRepository(self.db)
                        setup_repo.db.execute(
                            "UPDATE business_type_setup_status SET master_template_generated=0, master_template_path=NULL WHERE business_type=?",
                            (bt.name,)
                        )
                        setup_repo.db.commit()
                        self.console.print("[yellow]Regenerating template...[/yellow]")
                        self.console.print()
                        if self.setup_manager:
                            self.setup_manager.initialize_business_type(
                                business_type=bt.name,
                                console=self.console,
                            )
                        return
                    continue
                elif selected == 3:
                    # Edit with Codex
                    if os.name == 'nt':
                        proc = subprocess.Popen(
                            ["cmd", "/k", "codex", "--yolo"],
                            cwd=str(master_dir),
                            creationflags=subprocess.CREATE_NEW_CONSOLE
                        )
                    else:
                        proc = subprocess.Popen(
                            ["codex", "--yolo"],
                            cwd=str(master_dir),
                            start_new_session=True
                        )
                    self._spawned_processes.append(proc)
                    self.console.print("[green]Opened Codex editor in new window[/green]")
                    self.console.print()
                    continue
                elif selected == 4:
                    # Edit with Claude
                    if os.name == 'nt':
                        proc = subprocess.Popen(
                            ["cmd", "/k", "claude", "--dangerously-skip-permissions"],
                            cwd=str(master_dir),
                            creationflags=subprocess.CREATE_NEW_CONSOLE
                        )
                    else:
                        proc = subprocess.Popen(
                            ["claude", "--dangerously-skip-permissions"],
                            cwd=str(master_dir),
                            start_new_session=True
                        )
                    self._spawned_processes.append(proc)
                    self.console.print("[green]Opened Claude editor in new window[/green]")
                    self.console.print()
                    continue
                elif selected == 5:
                    # Edit prompt - open PROMPT.txt in nano (new window)
                    from ..agents.claude_runner import ensure_prompt_file, get_prompt_file_path
                    ensure_prompt_file(bt.name, master_dir)
                    prompt_path = get_prompt_file_path(master_dir)
                    nano_path = r"C:\Program Files\Git\usr\bin\nano.exe"
                    subprocess.Popen(
                        ["cmd", "/k", nano_path, str(prompt_path)],
                        creationflags=subprocess.CREATE_NEW_CONSOLE
                    )
                    self.console.print(f"[green]Opened prompt file in new window[/green]")
                    self.console.print()
                    Prompt.ask("[cyan]Press Enter when done editing[/cyan]")
                    self.console.print()
                    self.console.print("[dim]Use Regenerate to apply the new prompt.[/dim]")
                    continue
                elif selected == 6:
                    # Leave note for variants - edit noteForVariants.txt
                    note_path = master_dir / "noteForVariants.txt"
                    if not note_path.exists():
                        # Create file for legacy templates that don't have it
                        note_path.write_text("# Note for Variant Generation\n# Add guidance here to help the variant generator avoid mistakes.\n# This note will be included in the variant generation prompt.\n\n", encoding='utf-8')
                    nano_path = r"C:\Program Files\Git\usr\bin\nano.exe"
                    subprocess.Popen(
                        ["cmd", "/k", nano_path, str(note_path)],
                        creationflags=subprocess.CREATE_NEW_CONSOLE
                    )
                    self.console.print("[green]Opened note file in new window[/green]")
                    self.console.print()
                    Prompt.ask("[cyan]Press Enter when done editing[/cyan]")
                    continue
                elif selected == 7:
                    # Delete template
                    if Confirm.ask("Delete the master template?", default=False):
                        for f in master_dir.iterdir():
                            if f.is_file():
                                f.unlink()
                        # Reset database status
                        from ..database.repository import SetupStatusRepository
                        setup_repo = SetupStatusRepository(self.db)
                        setup_repo.db.execute(
                            "UPDATE business_type_setup_status SET master_template_generated=0, master_template_path=NULL WHERE business_type=?",
                            (bt.name,)
                        )
                        setup_repo.db.commit()
                        self.console.print("[yellow]Template deleted.[/yellow]")
                        Prompt.ask("Press Enter to continue")
                        return
                    continue
                elif selected == 8:
                    # Confirm - save template
                    from ..database.repository import SetupStatusRepository

                    setup_repo = SetupStatusRepository(self.db)
                    setup_repo.set_master_generated(bt.name, str(master_dir))

                    # Ensure noteForVariants.txt exists
                    note_path = master_dir / "noteForVariants.txt"
                    if not note_path.exists():
                        note_path.write_text("# Note for Variant Generation\n# Add guidance here to help the variant generator avoid mistakes.\n# This note will be included in the variant generation prompt.\n\n", encoding='utf-8')

                    self.console.print("[green]Template confirmed and saved![/green]")

                    Prompt.ask("Press Enter to continue")
                    return

    def _manage_variants(self):
        """Manage variant generation - simple status and prompts."""
        from ..database.repository import VariantGenerationQueueRepository, TemplateVariantRepository, SetupStatusRepository

        bt = self.current_business_type
        queue_repo = VariantGenerationQueueRepository(self.db)
        variant_repo = TemplateVariantRepository(self.db, bt.name)

        # Get current status
        stats = queue_repo.get_stats(bt.name)
        pending = stats.get('pending', 0)
        in_progress = stats.get('in_progress', 0)
        variant_stats = variant_repo.count_by_status()
        retired_count = variant_stats.get('retired', 0)
        # Count all non-retired variants (available + in_use)
        variant_count = variant_stats.get('available', 0) + variant_stats.get('in_use', 0)

        # Check if workers are already running (via callback)
        workers_running = False
        if self._is_variant_generation_running_callback:
            workers_running = self._is_variant_generation_running_callback()

        master_dir = self.config.templates_dir / bt.name / "_master"
        master_exists = (master_dir / "index.html").exists()

        # Check for incomplete variants (missing completed.txt or missing files on disk)
        # Exclude variants that are currently in the queue (pending or in_progress)
        from ..database.models import GenerationStatus
        templates_dir = self.config.templates_dir / bt.name
        queued_variants = set()
        queued_jobs = queue_repo.get_jobs_for_business_type(bt.name)
        for job in queued_jobs:
            if job.status in (GenerationStatus.PENDING, GenerationStatus.IN_PROGRESS):
                queued_variants.add(job.variant_name)

        incomplete_variants = []
        status_by_name = {}
        for row in variant_repo.db.fetchall(f"SELECT variant_name, status FROM template_variants_{bt.name}"):
            status_by_name[row['variant_name']] = row['status']
        if templates_dir.exists():
            for item in templates_dir.iterdir():
                if item.is_dir() and item.name.startswith("variant_"):
                    # Skip retired folders that were renamed on disk
                    if item.name.endswith("_retired"):
                        continue
                    # Skip variants currently being generated
                    if item.name in queued_variants:
                        continue
                    has_completed = (item / "completed.txt").exists()
                    if not has_completed:
                        incomplete_variants.append(item.name)

        # Drop any variants that are retired in the DB (folders may be renamed)
        incomplete_variants = [
            name for name in incomplete_variants
            if status_by_name.get(name) != 'retired'
        ]
        # Also check DB-registered variants that are missing on disk
        for variant in variant_repo.get_all():
            variant_status = variant.status.value if hasattr(variant.status, "value") else variant.status
            if variant_status == "retired":
                continue
            if variant.variant_name in queued_variants:
                continue
            variant_dir = templates_dir / variant.variant_name
            if not variant_dir.exists():
                incomplete_variants.append(variant.variant_name)

        self.console.print()

        # Show status and prompt based on state
        retired_str = f", {retired_count} retired" if retired_count > 0 else ""

        # Count incomplete variants not in DB (those in DB are already in variant_count)
        incomplete_not_in_db = sum(1 for v in incomplete_variants if v not in status_by_name)

        has_queue_activity = (pending + in_progress) > 0
        if in_progress > 0 or (workers_running and has_queue_activity):
            total_expected = variant_count + pending + in_progress + incomplete_not_in_db
            self.console.print(f"[cyan]Generating variants... {in_progress} in progress, {pending} pending, {variant_count} complete{retired_str}[/cyan]")
            self.console.print()
            if total_expected >= 10:
                self.console.print(f"[dim]Will have {total_expected} when complete[/dim]")
            else:
                self.console.print(f"[dim]{10 - total_expected} more variants needed to begin selling[/dim]")

        elif pending > 0:
            total_expected = variant_count + pending + in_progress + incomplete_not_in_db
            self.console.print(f"[yellow]{pending} variants pending, {variant_count} complete{retired_str}.[/yellow]")
            self.console.print()
            if total_expected >= 10:
                self.console.print(f"[dim]Will have {total_expected} when complete[/dim]")
            else:
                self.console.print(f"[dim]{10 - total_expected} more variants needed to begin selling[/dim]")
            if Confirm.ask("Start generation?", default=True):
                if self._start_variant_workers_callback:
                    self._start_variant_workers_callback()

        elif variant_count >= 10:
            self.console.print(f"[green]{variant_count} variants ready. Ready to sell![/green]")

        elif variant_count > 0:
            # Account for variants already queued or in progress
            total_expected = variant_count + pending + in_progress + incomplete_not_in_db
            needed = max(0, 10 - total_expected)
            self.console.print(f"[yellow]{variant_count} variants ready{retired_str}.[/yellow]")
            self.console.print()
            if needed > 0:
                self.console.print(f"[dim]{needed} more variants needed to begin selling[/dim]")
            elif total_expected >= 10:
                in_queue = pending + in_progress + incomplete_not_in_db
                self.console.print(f"[dim]{in_queue} in queue/incomplete, will have {total_expected} when complete[/dim]")
            if needed > 0 and Confirm.ask(f"Queue {needed} more variants?", default=True):
                # Find next available variant numbers
                existing_nums = set()
                templates_dir = self.config.templates_dir / bt.name
                if templates_dir.exists():
                    for item in templates_dir.iterdir():
                        if item.is_dir() and item.name.startswith("variant_"):
                            try:
                                num = int(item.name.split("_")[1])
                                existing_nums.add(num)
                            except (IndexError, ValueError):
                                pass
                # Also check queued variants (only pending/in_progress, not failed)
                for job in queued_jobs:
                    if job.status not in ('pending', 'in_progress'):
                        continue
                    try:
                        num = int(job.variant_name.split("_")[1])
                        existing_nums.add(num)
                    except (IndexError, ValueError):
                        pass

                # Find next N available numbers
                jobs = []
                next_num = 1
                while len(jobs) < needed:
                    if next_num not in existing_nums:
                        jobs.append((f"variant_{next_num}", 0))
                    next_num += 1

                queue_repo.enqueue_batch(bt.name, jobs)
                SetupStatusRepository(self.db).set_variants_queued(bt.name, variant_count + needed)
                self.console.print(f"[green]Queued {needed} variants.[/green]")

                if Confirm.ask("Start generation now?", default=True):
                    if self._start_variant_workers_callback:
                        self._start_variant_workers_callback()

        elif master_exists:
            self.console.print("[yellow]No variants. Master template exists.[/yellow]")
            if Confirm.ask("Generate 10 variants?", default=True):
                jobs = [(f"variant_{i+1}", 0) for i in range(10)]
                queue_repo.enqueue_batch(bt.name, jobs)
                SetupStatusRepository(self.db).set_variants_queued(bt.name, 10)
                self.console.print("[green]Queued 10 variants.[/green]")

                if Confirm.ask("Start generation now?", default=True):
                    if self._start_variant_workers_callback:
                        self._start_variant_workers_callback()
                        self.console.print("[cyan]Generating variants... 10 needed to begin selling[/cyan]")
        else:
            self.console.print("[yellow]No master template. Create one first.[/yellow]")

        # Check for incomplete variants and offer to fix them
        if incomplete_variants:
            self.console.print()
            self.console.print(f"[yellow]Found {len(incomplete_variants)} incomplete variant(s):[/yellow]")
            for v in sorted(incomplete_variants):
                self.console.print(f"  [dim]- {v}[/dim]")
            if Confirm.ask("Queue these for re-generation?", default=True):
                jobs = [(v, 0) for v in incomplete_variants]
                queue_repo.enqueue_batch(bt.name, jobs)
                self.console.print(f"[green]Queued {len(incomplete_variants)} variant(s) for re-generation.[/green]")
                if self._start_variant_workers_callback and Confirm.ask("Start generation now?", default=True):
                    self._start_variant_workers_callback()

        if Confirm.ask("Edit variants now?", default=False):
            self._edit_current_variant_menu()

    def _edit_current_variant_menu(self):
        """Browse and edit active variants (not retired)."""
        from ..database.repository import TemplateVariantRepository
        import re

        bt = self.current_business_type
        if not bt:
            self.console.print("[red]No business type selected.[/red]")
            Prompt.ask("Press Enter to continue")
            return

        variant_repo = TemplateVariantRepository(self.db, bt.name)

        # Get all non-retired variants, sorted by variant number
        all_variants = variant_repo.db.fetchall(f"""
            SELECT * FROM template_variants_{bt.name}
            WHERE status != 'retired'
            ORDER BY variant_name
        """)

        if not all_variants:
            self.console.print("[yellow]No variants available.[/yellow]")
            self.console.print("[dim]Generate variants first using 'Manage variants'.[/dim]")
            Prompt.ask("Press Enter to continue")
            return

        # Sort by variant number
        def get_variant_num(name: str) -> int:
            match = re.search(r'variant_(\d+)', name)
            return int(match.group(1)) if match else 999

        all_variants = sorted(all_variants, key=lambda r: get_variant_num(r['variant_name']))

        # Convert to TemplateVariant objects
        from ..database.models import TemplateVariant
        db_variants = [TemplateVariant.from_row(row) for row in all_variants]
        db_names = {v.variant_name for v in db_variants}

        # Include folder-only variants (no DB entry or incomplete)
        templates_dir = self.config.templates_dir / bt.name
        folder_only = []
        if templates_dir.exists():
            for item in templates_dir.iterdir():
                if item.is_dir() and item.name.startswith("variant_"):
                    if item.name.endswith("_retired"):
                        continue
                    if item.name in db_names:
                        continue
                    has_completed = (item / "completed.txt").exists()
                    folder_only.append({
                        "name": item.name,
                        "status": "incomplete" if not has_completed else "unregistered",
                        "selectable": False,
                    })

        # Build unified list with selectable flag
        variants = []
        for v in db_variants:
            variant_dir = templates_dir / v.variant_name
            has_completed = (variant_dir / "completed.txt").exists() if variant_dir.exists() else False
            selectable = bool(has_completed)
            status = v.status if selectable else "incomplete"
            variants.append({
                "variant": v,
                "name": v.variant_name,
                "status": status,
                "selectable": selectable,
            })
        for item in sorted(folder_only, key=lambda x: get_variant_num(x["name"])):
            variants.append(item)

        # Sort combined list by variant number
        variants.sort(key=lambda v: get_variant_num(v["name"]))

        # Get current and backup variant IDs
        current_variant = variant_repo.get_active()
        backup_variant = variant_repo.get_next()
        current_id = current_variant.id if current_variant else None
        backup_id = backup_variant.id if backup_variant else None

        def find_next_selectable(start_idx: int, direction: int) -> int:
            if not variants:
                return 0
            idx = start_idx
            for _ in range(len(variants)):
                idx = (idx + direction) % len(variants)
                if variants[idx].get("selectable", True):
                    return idx
            return start_idx

        selected = 0
        for i, v in enumerate(variants):
            if v.get("selectable", True) and v.get("variant") and v["variant"].id == current_id:
                selected = i
                break
        if not variants[selected].get("selectable", True):
            selected = find_next_selectable(selected, 1)

        while True:
            clear_screen(self.console)
            self._show_header()

            self.console.print("[green]Edit Variants[/green]")
            self.console.print("[dim]Select a variant to edit (up/down to navigate, Enter to select, Esc to go back)[/dim]")
            self.console.print()

            # Build variant list
            table = Table(show_header=False, box=None, padding=(0, 1))
            table.add_column("", width=3)
            table.add_column("Variant")
            table.add_column("Status")

            for i, v in enumerate(variants):
                prefix = "-> " if i == selected else "   "
                name = v["name"]

                # Add (current) or (backup) label
                label = ""
                if v.get("variant") and v["variant"].id == current_id:
                    label = " [cyan](current)[/cyan]"
                elif v.get("variant") and v["variant"].id == backup_id:
                    label = " [yellow](backup)[/yellow]"

                status_value = v.get("status")

                if not v.get("selectable", True):
                    table.add_row(prefix, f"[grey62]{name}{label}[/grey62]", f"[grey62]{status_value}[/grey62]")
                elif i == selected:
                    table.add_row(f"[black on bright_cyan]{prefix}[/black on bright_cyan]",
                                  f"[black on bright_cyan]{name}[/black on bright_cyan]{label}",
                                  f"[dim]{status_value}[/dim]")
                else:
                    table.add_row(prefix, f"{name}{label}", f"[dim]{status_value}[/dim]")

            self.console.print(table)
            self.console.print()

            key = self._get_keypress()

            if key == 'escape':
                return
            elif key == 'up':
                selected = find_next_selectable(selected, -1)
            elif key == 'down':
                selected = find_next_selectable(selected, 1)
            elif key == 'enter':
                if not variants[selected].get("selectable", True):
                    continue
                selectable_indices = [i for i, v in enumerate(variants) if v.get("selectable", True)]
                selectable_variants = [variants[i]["variant"] for i in selectable_indices]
                try:
                    selected_selectable = selectable_indices.index(selected)
                except ValueError:
                    continue
                new_index = self._edit_current_variant(bt.name, selectable_variants, selected_selectable)
                if new_index is None:
                    return  # Refresh - exit and re-enter to get updated variants list
                if 0 <= new_index < len(selectable_indices):
                    selected = selectable_indices[new_index]

    def _get_preview_lead_id(self, business_type: str) -> Optional[int]:
        preview_map = self.config.get('template_preview_lead_ids', {})
        if not isinstance(preview_map, dict):
            return None
        lead_id = preview_map.get(business_type)
        if lead_id is None:
            return None
        try:
            return int(lead_id)
        except (TypeError, ValueError):
            return None

    def _set_preview_lead_id(self, business_type: str, lead_id: Optional[int]) -> None:
        preview_map = self.config.get('template_preview_lead_ids', {})
        if not isinstance(preview_map, dict):
            preview_map = {}

        if lead_id is None:
            if business_type in preview_map:
                del preview_map[business_type]
        else:
            preview_map[business_type] = int(lead_id)

        self.config.set('template_preview_lead_ids', preview_map)
        self.config.save()

    def _get_preview_lead(self, business_type: str) -> Optional['Lead']:
        lead_repo = LeadRepository(self.db, business_type)
        preview_id = self._get_preview_lead_id(business_type)

        if preview_id:
            lead = lead_repo.get_by_id(preview_id)
            if lead and lead.status in (LeadStatus.NEW, LeadStatus.IGNORED):
                return lead

        pending = lead_repo.get_all_pending(limit=10)
        if pending:
            self._set_preview_lead_id(business_type, pending[0].id)
            return pending[0]

        return None

    def _select_preview_lead(self, business_type: str) -> Optional['Lead']:
        """Select a preview lead from active (new/ignored) leads."""
        lead_repo = LeadRepository(self.db, business_type)
        leads = lead_repo.get_all_pending(limit=10)

        if not leads:
            self.console.print("[yellow]No active leads available.[/yellow]")
            Prompt.ask("Press Enter to continue")
            return None

        preview_id = self._get_preview_lead_id(business_type)
        selected = 0
        if preview_id:
            for i, lead in enumerate(leads):
                if lead.id == preview_id:
                    selected = i
                    break

        while True:
            clear_screen(self.console)
            self._show_header()

            self.console.print(Panel("Select Preview Lead", box=box.ROUNDED))
            self.console.print("[dim]Showing the 10 active leads from the seller menu.[/dim]")
            self.console.print()

            table = Table(show_header=True, box=box.ROUNDED)
            table.add_column("#", style="dim", width=4)
            table.add_column("Business", width=28)
            table.add_column("City", width=16)
            table.add_column("Status", width=10)

            for i, lead in enumerate(leads):
                status = lead.status.value
                if i == selected:
                    table.add_row(
                        f"[black on bright_cyan]{i + 1}[/black on bright_cyan]",
                        f"[black on bright_cyan]{lead.business_name}[/black on bright_cyan]",
                        f"[black on bright_cyan]{lead.city or 'N/A'}[/black on bright_cyan]",
                        f"[black on bright_cyan]{status}[/black on bright_cyan]"
                    )
                else:
                    table.add_row(str(i + 1), lead.business_name, lead.city or "N/A", status)

            self.console.print(table)
            self.console.print()
            self.console.print("[dim]â†‘/â†“ to move, Enter to select, Esc to cancel[/dim]")

            key = self._get_keypress()

            if key == 'escape':
                return None
            elif key == 'up':
                selected = (selected - 1) % len(leads)
            elif key == 'down':
                selected = (selected + 1) % len(leads)
            elif key == 'enter':
                chosen = leads[selected]
                self._set_preview_lead_id(business_type, chosen.id)
                return chosen
            elif key.isdigit():
                idx = int(key) - 1
                if 0 <= idx < len(leads):
                    selected = idx

    def _edit_current_variant(self, business_type: str, variants: list, variant_index: int):
        """Edit the current variant - view, edit, or refresh demos.

        Returns the new variant index if user navigates left/right, or None if they go back.
        """
        from ..database.repository import DemoRepository, TemplateVariantRepository
        from ..templates.renderer import TemplateRenderer
        import shutil

        current_index = variant_index
        selected = 0

        while True:
            variant = variants[current_index]
            variant_dir = self.config.templates_dir / business_type / variant.variant_name

            if not variant_dir.exists():
                self.console.print(f"[red]Variant folder not found: {variant_dir}[/red]")
                Prompt.ask("Press Enter to continue")
                return None

            preview_lead = self._get_preview_lead(business_type)
            preview_label = "No preview lead selected"
            if preview_lead:
                preview_label = f"{preview_lead.business_name} ({preview_lead.city or 'N/A'})"

            options = [
                "View raw variant",
                "View populated variant",
                "Change preview lead",
                "Edit with Codex",
                "Edit with Claude",
                "Refresh demo sites",
                "Deploy to webserver",
                "Regenerate variant",
                "Back",
            ]
            menu_size = len(options)

            while True:
                clear_screen(self.console)
                self._show_header()

                self.console.print(f"[green]Editing variant:[/green] {variant.variant_name} [dim]({current_index + 1}/{len(variants)})[/dim]")
                self.console.print(f"[dim]Path: {variant_dir}[/dim]")
                self.console.print(f"[dim]Preview lead: {preview_label}[/dim]")
                self.console.print()

                # Build menu table
                table = Table(show_header=False, box=None, padding=(0, 1))
                table.add_column("Key", width=5)
                table.add_column("Action")

                for i, opt in enumerate(options):
                    num = i + 1
                    if i == selected:
                        table.add_row(f"[black on bright_cyan]\\[{num}][/black on bright_cyan]", f"[black on bright_cyan]{opt}[/black on bright_cyan]")
                    else:
                        table.add_row(f"[cyan]\\[{num}][/cyan]", f"{opt}")

                self.console.print(table)
                self.console.print()
                self.console.print("[dim]↑/↓ to move, ←/→ to switch variant, Enter to select, Esc to go back[/dim]")

                key = self._get_keypress()

                if key == 'escape':
                    return current_index
                elif key == 'left':
                    current_index = (current_index - 1) % len(variants)
                    break  # Break inner loop to reload variant
                elif key == 'right':
                    current_index = (current_index + 1) % len(variants)
                    break  # Break inner loop to reload variant
                elif key == 'up':
                    selected = (selected - 1) % menu_size
                elif key == 'down':
                    selected = (selected + 1) % menu_size
                elif key in ('1', '2', '3', '4', '5', '6', '7', '8', '9'):
                    selected = int(key) - 1
                elif key == 'enter':
                    if selected == 0:
                        # View variant in browser
                        index_path = variant_dir / "index.html"
                        if index_path.exists():
                            open_in_browser(f"file://{index_path}")
                            self.console.print("[dim]Opened variant in browser.[/dim]")
                        else:
                            self.console.print("[red]index.html not found[/red]")
                        continue
                    elif selected == 1:
                        # View populated template with selected lead
                        if not preview_lead:
                            self.console.print("[yellow]No active leads available to preview.[/yellow]")
                            Prompt.ask("Press Enter to continue")
                            continue

                        if not variant.folder_path:
                            variant.folder_path = f"{business_type}/{variant.variant_name}"

                        enriched_repo = EnrichedDataRepository(self.db, business_type)
                        photo_repo = PhotoRepository(self.db, business_type)
                        demo_repo = DemoRepository(self.db, business_type)
                        enriched = enriched_repo.get_by_lead(preview_lead.id)
                        photos = photo_repo.get_by_lead(preview_lead.id)

                        # Only use photos that still exist on disk
                        valid_photos = []
                        for photo in photos:
                            if photo.local_path and Path(photo.local_path).exists():
                                valid_photos.append(photo)

                        if not valid_photos:
                            from ..database.models import Photo

                            demo = demo_repo.get_primary_for_lead(preview_lead.id)
                            if not demo:
                                demo = demo_repo.get_backup_for_lead(preview_lead.id)

                            demo_photos_dir = None
                            if demo and demo.output_folder:
                                demo_photos_dir = Path(demo.output_folder) / "photos"

                            if demo_photos_dir and demo_photos_dir.exists():
                                demo_photo_files = [
                                    p for p in sorted(demo_photos_dir.iterdir())
                                    if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
                                ]
                                for i, photo_path in enumerate(demo_photo_files[:6]):
                                    valid_photos.append(Photo(
                                        lead_id=preview_lead.id,
                                        photo_url='',
                                        local_path=str(photo_path),
                                        photo_type='general',
                                        is_primary=(i == 0)
                                    ))

                        # Always re-render from current template (no caching)
                        renderer = TemplateRenderer(self.config.templates_dir)

                        preview_root = self.config.demos_dir / "_template_previews" / business_type / variant.variant_name
                        preview_root.mkdir(parents=True, exist_ok=True)

                        html_content = renderer.render_template(variant, preview_lead, valid_photos, enriched)
                        preview_file = preview_root / "index.html"
                        with open(preview_file, 'w', encoding='utf-8') as f:
                            f.write(html_content)
                            f.flush()
                            os.fsync(f.fileno())

                        renderer.copy_static_assets(variant, preview_root)

                        if valid_photos:
                            photos_dir = preview_root / "photos"
                            photos_dir.mkdir(exist_ok=True)
                            for photo in valid_photos:
                                src = Path(photo.local_path)
                                if src.exists():
                                    shutil.copy2(src, photos_dir / src.name)
                        else:
                            # Clean old preview photos if none are available
                            photos_dir = preview_root / "photos"
                            if photos_dir.exists():
                                shutil.rmtree(photos_dir)

                        open_in_browser(preview_file.as_uri())
                        self.console.print("[dim]Opened populated template preview.[/dim]")
                        continue
                    elif selected == 2:
                        # Change preview lead
                        selected_lead = self._select_preview_lead(business_type)
                        if selected_lead:
                            preview_lead = selected_lead
                        continue
                    elif selected == 3:
                        # Edit with Codex (--yolo flag)
                        if os.name == 'nt':
                            proc = subprocess.Popen(
                                ["cmd", "/k", "codex", "--yolo", "--search"],
                                cwd=str(variant_dir),
                                creationflags=subprocess.CREATE_NEW_CONSOLE
                            )
                        else:
                            proc = subprocess.Popen(
                                ["codex", "--yolo", "--search"],
                                cwd=str(variant_dir),
                                start_new_session=True
                            )
                        self._spawned_processes.append(proc)
                        self.console.print("[green]Opened Codex editor in new window (yolo mode)[/green]")
                        self.console.print()
                        continue
                    elif selected == 4:
                        # Edit with Claude (--dangerously-skip-permissions flag)
                        if os.name == 'nt':
                            proc = subprocess.Popen(
                                ["cmd", "/k", "claude", "--dangerously-skip-permissions"],
                                cwd=str(variant_dir),
                                creationflags=subprocess.CREATE_NEW_CONSOLE
                            )
                        else:
                            proc = subprocess.Popen(
                                ["claude", "--dangerously-skip-permissions"],
                                cwd=str(variant_dir),
                                start_new_session=True
                            )
                        self._spawned_processes.append(proc)
                        self.console.print("[green]Opened Claude editor in new window[/green]")
                        self.console.print()
                        continue
                    elif selected == 5:
                        # Refresh demo sites - recreate all non-sold demo index.html files
                        self._refresh_demo_sites(business_type, variant)
                        continue
                    elif selected == 6:
                        # Deploy to webserver (Cloudflare) - quick deploy
                        self._quick_deploy_cloudflare()
                        continue
                    elif selected == 7:
                        # Regenerate variant
                        if Confirm.ask(f"Regenerate {variant.variant_name}? This will delete all files and queue for regeneration.", default=False):
                            import shutil
                            master_dir = self.config.templates_dir / business_type / "_master"
                            master_index = master_dir / "index.html"

                            if not master_index.exists():
                                self.console.print("[red]Master template index.html not found![/red]")
                                Prompt.ask("Press Enter to continue")
                                continue

                            # Delete all files in variant directory
                            for f in variant_dir.iterdir():
                                if f.is_file():
                                    f.unlink()
                                elif f.is_dir():
                                    shutil.rmtree(f)

                            # Copy index.html from master
                            shutil.copy(master_index, variant_dir / "index.html")

                            # Delete variant from DB and decrement completed count
                            from ..database.repository import VariantGenerationQueueRepository, SetupStatusRepository, TemplateVariantRepository
                            variant_repo = TemplateVariantRepository(self.db, business_type)
                            variant_repo.delete(variant.id)
                            # Reassign queue positions to close the gap left by deletion
                            variant_repo.reassign_queue_positions()
                            setup_repo = SetupStatusRepository(self.db)
                            setup_repo.decrement_variants_completed(business_type)

                            # Queue this variant for regeneration
                            queue_repo = VariantGenerationQueueRepository(self.db)
                            queue_repo.enqueue(
                                business_type=business_type,
                                variant_name=variant.variant_name,
                                style_index=0
                            )

                            self.console.print(f"[green]{variant.variant_name} queued for regeneration.[/green]")
                            Prompt.ask("Press Enter to continue")
                            return None  # Return None to refresh the variants list
                        continue
                    elif selected == 8:
                        # Back
                        return current_index

    def _refresh_demo_sites(self, business_type: str, variant):
        """Delete non-sold demos so they get regenerated. Preserves sold demos."""
        import shutil
        from ..database.repository import DemoRepository

        self.console.print()
        self.console.print("[cyan]Deleting non-sold demos...[/cyan]")

        demo_repo = DemoRepository(self.db, business_type)
        slug_repo = DemoSlugRepository(self.db)
        leads_table = f"leads_{business_type}"
        demos_table = f"demos_{business_type}"
        variants_table = f"template_variants_{business_type}"

        # Get demos for non-sold leads only
        non_sold_demos = self.db.fetchall(f"""
            SELECT d.* FROM {demos_table} d
            LEFT JOIN {leads_table} l ON d.lead_id = l.id
            WHERE l.status NOT IN ('sold', 'follow_up') OR l.id IS NULL
        """)

        deleted = 0
        variant_ids_to_return = set()

        for row in non_sold_demos:
            demo_id = row['id']
            output_folder = row['output_folder']
            lead_id = row['lead_id']
            variant_id = row['template_variant_id']
            slug = row['slug']

            try:
                # Track variant to return to pool
                if variant_id:
                    variant_ids_to_return.add(variant_id)

                # Delete demo folder (output_folder is already full path)
                demo_path = Path(output_folder)
                if demo_path.exists():
                    shutil.rmtree(demo_path)

                # Unregister slug from registry
                if slug:
                    base_slug = slug.replace('-backup', '')
                    slug_repo.unregister_slug(base_slug)

                # Delete demo from DB
                self.db.execute(f"DELETE FROM {demos_table} WHERE id = ?", (demo_id,))

                # Clear demo reference from lead
                if lead_id:
                    self.db.execute(f"UPDATE {leads_table} SET demo_id = NULL, demo_url = NULL WHERE id = ?", (lead_id,))

                deleted += 1
            except Exception as e:
                self.console.print(f"[red]Error deleting {output_folder}: {e}[/red]")

        # Return variants to available pool (only if they're in_use and no longer assigned to any demo)
        for variant_id in variant_ids_to_return:
            # Check if this variant is still used by any remaining demo
            still_used = self.db.fetchone(f"""
                SELECT id FROM {demos_table} WHERE template_variant_id = ?
            """, (variant_id,))
            if not still_used:
                self.db.execute(f"""
                    UPDATE {variants_table}
                    SET status = 'available', assigned_demo_id = NULL
                    WHERE id = ? AND status = 'in_use'
                """, (variant_id,))

        self.db.commit()

        # Count sold demos that were preserved
        sold_demos = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {demos_table} d
            JOIN {leads_table} l ON d.lead_id = l.id
            WHERE l.status = 'sold'
        """)
        skipped = sold_demos['count'] if sold_demos else 0

        self.console.print()
        self.console.print(f"[green]Deleted {deleted} demo(s)[/green]")
        if skipped > 0:
            self.console.print(f"[yellow]Preserved {skipped} sold demo(s)[/yellow]")
        self.console.print("[cyan]Demos will regenerate if daemons are active[/cyan]")

        Prompt.ask("\nPress Enter to continue")

    def _quick_deploy_cloudflare(self):
        """Quick deploy to Cloudflare without menu."""
        from ..deploy.cloudflare import CloudflareDeployer

        self.console.print()

        # Check if project is configured
        if not self.config.cloudflare_project:
            self.console.print("[red]Cloudflare not configured. Use main menu Deploy option first.[/red]")
            Prompt.ask("\nPress Enter to continue")
            return

        self.console.print("[cyan]Deploying to Cloudflare Pages...[/cyan]")
        self.console.print("[dim]This may take a minute...[/dim]")

        deployer = CloudflareDeployer(
            project_name=self.config.cloudflare_project,
            output_dir=self.config.demos_dir,
            public_url=self.config.public_base_url
        )
        result = deployer.deploy()

        self.console.print()
        if result.success:
            if self.current_business_type:
                demo_repo = DemoRepository(self.db, self.current_business_type.name)
                demo_repo.mark_all_synced()
            self.console.print(f"[green]Deployed successfully![/green]")
            self.console.print(f"[cyan]URL:[/cyan] {result.url}")
        else:
            self.console.print(f"[red]Deploy failed:[/red] {result.message}")

        Prompt.ask("\nPress Enter to continue")

    def _reset_cloudflare_project(self):
        """Reset Cloudflare project and redeploy landing pages."""
        from ..deploy.cloudflare import CloudflareDeployer

        self.console.print()
        self.console.print("[cyan]Resetting Cloudflare project...[/cyan]")
        self.console.print("[dim]This will delete all deployed content and redeploy the landing pages.[/dim]")

        deployer = CloudflareDeployer(
            project_name=self.config.cloudflare_project,
            output_dir=self.config.demos_dir,
            public_url=self.config.public_base_url
        )

        # Step 1: Reset the project
        self.console.print("[dim]Deleting and recreating project...[/dim]")
        result = deployer.reset_project()

        if not result.success:
            self.console.print(f"[red]Reset failed:[/red] {result.message}")
            return

        self.console.print("[green]Project reset.[/green]")

        # Step 2: Redeploy to restore index.html and 404.html
        self.console.print("[dim]Redeploying landing pages...[/dim]")
        result = deployer.deploy()

        if result.success:
            self.console.print(f"[green]Landing pages restored![/green]")
            self.console.print(f"[cyan]URL:[/cyan] {result.url}")
        else:
            self.console.print(f"[yellow]Warning: Landing pages not deployed:[/yellow] {result.message}")
            self.console.print("[dim]Use 'Deploy to Cloudflare' from the main menu to deploy manually.[/dim]")

    def _deploy_cloudflare(self):
        """Deploy demos to Cloudflare Pages."""
        from ..deploy.cloudflare import CloudflareDeployer

        clear_screen(self.console)
        self._show_header()

        self.console.print(Panel("Deploy to Cloudflare Pages", box=box.ROUNDED))
        self.console.print()

        # Check if wrangler is installed
        installed, version = CloudflareDeployer.check_wrangler_installed()
        if not installed:
            self.console.print(f"[red]{version}[/red]")
            self.console.print()
            self.console.print("[cyan]To install wrangler:[/cyan]")
            self.console.print("  npm install -g wrangler")
            self.console.print()
            self.console.print("[cyan]Then login:[/cyan]")
            self.console.print("  wrangler login")
            Prompt.ask("\nPress Enter to continue")
            return

        self.console.print(f"[green]Wrangler installed:[/green] {version}")

        # Check if logged in
        logged_in, msg = CloudflareDeployer.check_logged_in()
        if not logged_in:
            self.console.print(f"[red]{msg}[/red]")
            self.console.print()
            self.console.print("[cyan]Run this command to login:[/cyan]")
            self.console.print("  wrangler login")
            Prompt.ask("\nPress Enter to continue")
            return

        self.console.print(f"[green]Logged in to Cloudflare[/green]")
        self.console.print()

        # Get or set project name
        project_name = self.config.cloudflare_project
        if not project_name:
            self.console.print("[yellow]No Cloudflare project configured.[/yellow]")
            self.console.print()
            self.console.print("[dim]Enter a project name (e.g., 'my-demos' or 'magnum-demos')[/dim]")
            self.console.print("[dim]This will be your URL: https://[project-name].pages.dev[/dim]")
            self.console.print()
            project_name = Prompt.ask("Project name")
            if not project_name:
                return
            self.config.cloudflare_project = project_name
            self.console.print(f"[green]Project name saved: {project_name}[/green]")
            self.console.print()

        # Show deploy options
        options = [
            "Deploy now",
            "Change project name",
            "Cancel",
        ]
        selected = 0

        while True:
            clear_screen(self.console)
            self._show_header()

            self.console.print(Panel("Deploy to Cloudflare Pages", box=box.ROUNDED))
            self.console.print()
            self.console.print(f"[cyan]Project:[/cyan] {self.config.cloudflare_project}")
            self.console.print(f"[cyan]URL:[/cyan] {self.config.public_base_url}")
            self.console.print(f"[cyan]Output dir:[/cyan] {self.config.demos_dir}")
            self.console.print()

            table = Table(show_header=False, box=None, padding=(0, 1))
            table.add_column("Key", width=5)
            table.add_column("Action")

            for i, opt in enumerate(options):
                if i == selected:
                    table.add_row(f"[black on bright_cyan]\\[{i+1}][/black on bright_cyan]", f"[black on bright_cyan]{opt}[/black on bright_cyan]")
                else:
                    table.add_row(f"[cyan]\\[{i+1}][/cyan]", opt)

            self.console.print(table)
            self.console.print()
            self.console.print("[dim]↑/↓ to move, Enter to select, Esc to go back[/dim]")

            key = self._get_keypress()

            if key == 'escape':
                return
            elif key == 'up':
                selected = (selected - 1) % len(options)
            elif key == 'down':
                selected = (selected + 1) % len(options)
            elif key in ('1', '2', '3'):
                selected = int(key) - 1
            elif key == 'enter':
                if selected == 0:
                    # Deploy now
                    self.console.print()
                    self.console.print("[cyan]Deploying to Cloudflare Pages...[/cyan]")
                    self.console.print("[dim]This may take a minute...[/dim]")
                    self.console.print()

                    deployer = CloudflareDeployer(
                        project_name=self.config.cloudflare_project,
                        output_dir=self.config.demos_dir,
                        public_url=self.config.public_base_url
                    )
                    result = deployer.deploy()

                    if result.success:
                        if self.current_business_type:
                            demo_repo = DemoRepository(self.db, self.current_business_type.name)
                            demo_repo.mark_all_synced()
                        self.console.print(f"[green]Deployed successfully![/green]")
                        self.console.print(f"[cyan]URL:[/cyan] {result.url}")
                    else:
                        self.console.print(f"[red]Deploy failed:[/red] {result.message}")

                    Prompt.ask("\nPress Enter to continue")
                    return

                elif selected == 1:
                    # Change project name
                    self.console.print()
                    new_name = Prompt.ask("New project name", default=self.config.cloudflare_project)
                    if new_name:
                        self.config.cloudflare_project = new_name
                        self.console.print(f"[green]Project name updated to: {new_name}[/green]")
                elif selected == 2:
                    # Cancel
                    return

    def _clear_data(self):
        """Clear all leads for the current business type."""
        import shutil
        from ..database.repository import SetupStatusRepository, TemplateVariantRepository, VariantGenerationQueueRepository

        bt = self.current_business_type
        stats = self._get_stats()
        total = stats.get('total', 0)

        # Count variants (folders and database)
        variant_repo = TemplateVariantRepository(self.db, bt.name)
        queue_repo = VariantGenerationQueueRepository(self.db)
        variant_db_count = variant_repo.count()
        queue_count = queue_repo.get_pending_count(bt.name) + queue_repo.get_in_progress_count()

        # Count variant folders (excluding _master)
        templates_dir = self.config.templates_dir / bt.name
        variant_folders = []
        if templates_dir.exists():
            variant_folders = [d for d in templates_dir.iterdir() if d.is_dir() and d.name != "_master"]

        has_variants = len(variant_folders) > 0 or variant_db_count > 0 or queue_count > 0
        master_dir = self.config.templates_dir / bt.name / "_master"

        # Check for orphaned demo folders on disk (not tracked in database)
        # With flat URL structure, scan entire output/ and filter by business_type via slug registry
        slug_repo = DemoSlugRepository(self.db)
        output_dir = self.config.demos_dir
        orphan_demo_folders = []
        if output_dir.exists():
            # Get all demo slugs currently in the database for this business type
            demos_table = f"demos_{bt.name}"
            known_slugs = set()
            try:
                rows = self.db.fetchall(f"SELECT slug FROM {demos_table}")
                known_slugs = {row['slug'] for row in rows}
            except:
                pass

            for d in output_dir.iterdir():
                if d.is_dir():
                    # Skip special files like index.html, 404.html at root
                    folder_name = d.name
                    # Check if this folder belongs to current business type via slug registry
                    owner_type = slug_repo.get_business_type(folder_name)
                    if owner_type == bt.name:
                        # This folder belongs to current business type
                        # Check if it's tracked in demos table (remove -backup suffix for comparison)
                        base_slug = folder_name.replace('-backup', '')
                        if base_slug not in known_slugs and folder_name not in known_slugs:
                            orphan_demo_folders.append(d)
                    elif owner_type is None:
                        # Not in slug registry - could be legacy folder from old structure
                        # Check if it looks like a demo folder (has index.html)
                        if (d / "index.html").exists():
                            # Legacy orphan - not in registry, so we don't know who owns it
                            # Only add if it starts with buffer-{bt.name} (buffer demos)
                            if folder_name.startswith(f"buffer-{bt.name}"):
                                orphan_demo_folders.append(d)

        # Check if there's anything to clear
        if total == 0 and not has_variants and not master_dir.exists() and len(orphan_demo_folders) == 0:
            self.console.print(f"\n[yellow]No data to clear for {bt.display_name}.[/yellow]")
            Prompt.ask("Press Enter to continue")
            return

        # --- LEADS ---
        demos_were_deleted = False
        demo_repo = DemoRepository(self.db, bt.name)
        photo_repo = PhotoRepository(self.db, bt.name)
        demo_count = demo_repo.count_all()
        photo_count = photo_repo.count_all()

        if total > 0:
            self.console.print(f"\n[cyan]Leads:[/cyan] {total} leads, {demo_count} demos, {photo_count} photos")
            if Confirm.ask("Delete all leads and websites?", default=False):
                if self._stop_buffer_workers_callback:
                    self._stop_buffer_workers_callback(bt.name)
                if self._clear_demos_callback:
                    self._clear_demos_callback(bt.name)
                if self._clear_import_history_callback:
                    self._clear_import_history_callback(bt.name)
                lead_repo = LeadRepository(self.db, bt.name)
                lead_repo.delete_all()
                self.console.print(f"[green]Cleared leads and websites.[/green]")
                demos_were_deleted = True
                # Update counts after deletion
                demo_count = 0
                photo_count = 0
                orphan_demo_folders = []
        elif len(orphan_demo_folders) > 0:
            # Orphaned demo folders exist on disk but not in database
            self.console.print(f"\n[cyan]Orphaned demo folders:[/cyan] {len(orphan_demo_folders)} folders on disk (not in database)")
            if Confirm.ask("Delete orphaned demo folders?", default=False):
                for folder in orphan_demo_folders:
                    if folder.exists():
                        try:
                            shutil.rmtree(folder)
                            # Also unregister from slug registry
                            slug_repo.unregister_slug(folder.name)
                        except Exception as e:
                            self.console.print(f"[red]Failed to delete {folder.name}: {e}[/red]")
                self.console.print(f"[green]Cleared orphaned demo folders.[/green]")
                demos_were_deleted = True
                orphan_demo_folders = []
        else:
            self.console.print(f"\n[yellow]No lead data to clear for {bt.display_name}.[/yellow]")

        # --- DEMO SITES ONLY (keep leads) ---
        if not demos_were_deleted and (demo_count > 0 or len(orphan_demo_folders) > 0):
            self.console.print(f"\n[cyan]Demo sites:[/cyan] {demo_count} demos, {photo_count} photos, {len(orphan_demo_folders)} orphan folders")
            if Confirm.ask("Clear demo sites only (keeps leads)?", default=False):
                if self._stop_buffer_workers_callback:
                    self._stop_buffer_workers_callback(bt.name)
                if self._clear_demos_callback:
                    self._clear_demos_callback(bt.name)
                # Also delete orphan folders (check exists - some may have been deleted by _clear_demos_callback)
                for folder in orphan_demo_folders:
                    if folder.exists():
                        try:
                            shutil.rmtree(folder)
                            # Also unregister from slug registry
                            slug_repo.unregister_slug(folder.name)
                        except Exception as e:
                            self.console.print(f"[red]Failed to delete {folder.name}: {e}[/red]")
                self.console.print(f"[green]Cleared demo sites (leads preserved).[/green]")
                self.console.print("[cyan]Remember to reset the Cloudflare project to see changes live.[/cyan]")
                demos_were_deleted = True

        # --- RETIRED VARIANTS (ask before delete) ---
        retired_count = variant_repo.db.fetchone(f"""
            SELECT COUNT(*) as count FROM template_variants_{bt.name}
            WHERE status = 'retired'
        """)
        if retired_count and retired_count['count'] > 0:
            self.console.print(f"\n[cyan]Retired variants:[/cyan] {retired_count['count']} retired")
            if Confirm.ask("Unretire all variants?", default=False):
                self._unretire_variants(bt.name, variant_repo)

        # --- UNFINISHED VARIANTS (folder exists but no completed.txt or not in database) ---
        unfinished_folders = []
        if templates_dir.exists():
            # Get all variant names in database
            db_variants = set()
            db_status = {}
            try:
                rows = variant_repo.db.fetchall(f"SELECT variant_name, status FROM template_variants_{bt.name}")
                db_variants = {row['variant_name'] for row in rows}
                db_status = {row['variant_name']: row['status'] for row in rows}
            except:
                pass

            for folder in variant_folders:
                # Skip retired folders renamed on disk
                if folder.name.endswith("_retired"):
                    continue
                completed_file = folder / "completed.txt"
                # Skip variants retired in DB
                if db_status.get(folder.name) == 'retired':
                    continue
                # Unfinished if: no completed.txt OR not in database
                if not completed_file.exists() or folder.name not in db_variants:
                    unfinished_folders.append(folder)

        if unfinished_folders:
            self.console.print(f"\n[cyan]Unfinished variants:[/cyan] {len(unfinished_folders)} folders without completed.txt or missing from database")
            if Confirm.ask("Delete unfinished variant folders?", default=False):
                self._delete_unfinished_variants(unfinished_folders)
                # Update variant_folders list to exclude deleted ones
                variant_folders = [f for f in variant_folders if f not in unfinished_folders]

        # --- VARIANT QUEUE ONLY (separate from deleting actual variants) ---
        if queue_count > 0:
            self.console.print(f"\n[cyan]Variant generation queue:[/cyan] {queue_count} jobs pending/in-progress")
            if Confirm.ask("Clear variant generation queue (keeps existing variants)?", default=False):
                deleted_queue = queue_repo.delete_for_business_type(bt.name)
                self.console.print(f"[green]Cleared {deleted_queue} queued jobs.[/green]")
                queue_count = 0  # Update count

        # --- VARIANTS ---
        # Recalculate has_variants after potential deletions
        variant_db_count = variant_repo.count()
        has_variants = len(variant_folders) > 0 or variant_db_count > 0 or queue_count > 0
        if has_variants:
            self.console.print(f"\n[cyan]Variants:[/cyan] {len(variant_folders)} folders, {variant_db_count} in db, {queue_count} queued")
            if Confirm.ask("Delete all variants?", default=False):
                self._delete_variants(bt.name, variant_folders, variant_repo, queue_repo)

        # --- MASTER TEMPLATE ---
        if master_dir.exists():
            self.console.print(f"\n[cyan]Master template exists.[/cyan]")
            if Confirm.ask("Delete master template?", default=False):
                shutil.rmtree(master_dir)
                setup_repo = SetupStatusRepository(self.db)
                setup_repo.db.execute(
                    "UPDATE business_type_setup_status SET master_template_generated=0, master_template_path=NULL WHERE business_type=?",
                    (bt.name,)
                )
                setup_repo.db.commit()
                self.console.print(f"[green]Deleted master template.[/green]")

        # --- CLOUDFLARE PROJECT ---
        if self.config.cloudflare_project:
            self.console.print(f"\n[cyan]Cloudflare project:[/cyan] {self.config.cloudflare_project}")
            if Confirm.ask("Reset Cloudflare project (deletes all deployed content)?", default=False):
                self._reset_cloudflare_project()

        # --- SOURCE PHOTOS (temporary data folder) ---
        photos_dir = self.config.photos_dir / bt.name
        if photos_dir.exists():
            # Count photos and folders
            photo_folders = [d for d in photos_dir.iterdir() if d.is_dir()]
            total_photos = sum(len(list(d.glob("*.jpg"))) for d in photo_folders)
            if photo_folders or total_photos > 0:
                self.console.print(f"\n[cyan]Temporary data:[/cyan] {total_photos} photos in {len(photo_folders)} folders")
                if Confirm.ask("Delete all temporary data?", default=True):
                    deleted_photos = 0
                    deleted_folders = 0
                    for folder in photo_folders:
                        try:
                            for photo in folder.glob("*.jpg"):
                                photo.unlink()
                                deleted_photos += 1
                            folder.rmdir()
                            deleted_folders += 1
                        except Exception as e:
                            self.console.print(f"[red]Failed to delete {folder.name}: {e}[/red]")
                    self.console.print(f"[green]Deleted {deleted_photos} photos from {deleted_folders} folders.[/green]")

        # --- ORPHAN CLAUDE PROCESSES ---
        self._offer_kill_orphan_claude_processes()

        Prompt.ask("\nPress Enter to continue")

    def _delete_variants(self, business_type: str, variant_folders: list, variant_repo, queue_repo):
        """Delete all variants - folders, database records, queue jobs, and demo sites."""
        import shutil
        import time
        from ..database.repository import SetupStatusRepository

        # Stop variant workers first to release file handles
        if self._stop_variant_workers_callback:
            self.console.print("[dim]Stopping variant workers...[/dim]")
            self._stop_variant_workers_callback()
            # Wait for Claude subprocesses to release file handles
            time.sleep(2)

        # Delete variant folders with retry
        deleted_folders = 0
        failed_folders = []
        for folder in variant_folders:
            success = False
            for attempt in range(3):
                try:
                    shutil.rmtree(folder)
                    deleted_folders += 1
                    success = True
                    break
                except Exception:
                    if attempt < 2:
                        time.sleep(1)
            if not success:
                failed_folders.append(folder)

        if failed_folders:
            self.console.print(f"[yellow]Could not delete {len(failed_folders)} folder(s) - files may be in use or corrupted by nul file.[/yellow]")
            for f in failed_folders:
                self.console.print(f"[dim]  - {f.name}[/dim]")
                self.console.print(f"[dim]    Try: del \"\\\\?\\{f}\\nul\"[/dim]")

        # Delete from database
        deleted_db = variant_repo.delete_all()

        # Delete queue jobs
        deleted_queue = queue_repo.delete_for_business_type(business_type)

        # Reset setup status variant counts
        setup_repo = SetupStatusRepository(self.db)
        setup_repo.db.execute(
            "UPDATE business_type_setup_status SET variants_queued=0, variants_completed=0 WHERE business_type=?",
            (business_type,)
        )
        setup_repo.db.commit()

        # Also clear demo sites when variants are deleted
        if self._clear_demos_callback:
            self._clear_demos_callback(business_type)
            self.console.print(f"[green]Cleared demo sites[/green]")

        self.console.print(f"[green]Deleted {deleted_folders} variant folders[/green]")
        self.console.print(f"[green]Deleted {deleted_db} variants from database[/green]")
        self.console.print(f"[green]Deleted {deleted_queue} queued jobs[/green]")

    def _delete_unfinished_variants(self, unfinished_folders: list):
        """Delete unfinished variant folders (no completed.txt or not in database)."""
        import shutil
        import time

        # Stop variant workers first to release file handles
        if self._stop_variant_workers_callback:
            self.console.print("[dim]Stopping variant workers...[/dim]")
            self._stop_variant_workers_callback()
            time.sleep(2)

        deleted_count = 0
        failed_folders = []
        for folder in unfinished_folders:
            success = False
            for attempt in range(3):
                try:
                    shutil.rmtree(folder)
                    deleted_count += 1
                    success = True
                    break
                except Exception:
                    if attempt < 2:
                        time.sleep(1)
            if not success:
                failed_folders.append(folder)

        if failed_folders:
            self.console.print(f"[yellow]Could not delete {len(failed_folders)} folder(s) - files may be in use or corrupted by nul file.[/yellow]")
            for f in failed_folders:
                self.console.print(f"[dim]  - {f.name}[/dim]")
                self.console.print(f"[dim]    Try: del \"\\\\?\\{f}\\nul\"[/dim]")

        self.console.print(f"[green]Deleted {deleted_count} unfinished variant folders.[/green]")

    def _unretire_variants(self, business_type: str, variant_repo):
        """Unretire all variants - update database and rename folders back."""
        # Get retired variants before updating (for folder rename)
        retired_variants = variant_repo.db.fetchall(f"""
            SELECT variant_name FROM template_variants_{business_type}
            WHERE status = 'retired'
        """)

        # Rename folders back (remove _retired suffix)
        templates_dir = self.config.templates_dir / business_type
        renamed_count = 0
        for row in retired_variants:
            variant_name = row['variant_name']
            retired_folder = templates_dir / f"{variant_name}_retired"
            original_folder = templates_dir / variant_name
            if retired_folder.exists() and not original_folder.exists():
                try:
                    retired_folder.rename(original_folder)
                    renamed_count += 1
                except Exception as e:
                    self.console.print(f"[yellow]Failed to rename {variant_name}_retired: {e}[/yellow]")

        # Update database - change status back to available
        variant_repo.db.execute(f"""
            UPDATE template_variants_{business_type}
            SET status = 'available',
                retired_at = NULL,
                retired_to_customer = NULL,
                queue_position = NULL
            WHERE status = 'retired'
        """)
        variant_repo.db.commit()

        # Reassign queue positions sorted by variant number
        assigned_count = variant_repo.reassign_queue_positions()

        self.console.print(f"[green]Unretired all variants in database[/green]")
        if renamed_count > 0:
            self.console.print(f"[green]Renamed {renamed_count} folder(s) back to original names[/green]")
        self.console.print(f"[green]Assigned {assigned_count} variants to queue positions 1-10[/green]")

    def _offer_kill_orphan_claude_processes(self):
        """Offer to kill orphan Claude processes from previous sessions."""
        import sys
        import subprocess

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
                lines = [l for l in result.stdout.strip().split('\n') if 'claude.exe' in l.lower()]
                if lines:
                    self.console.print(f"\n[cyan]Potential orphan Claude processes:[/cyan] {len(lines)} claude.exe process(es) running")
                    if Confirm.ask("Kill potential orphan Claude processes?", default=False):
                        subprocess.run(
                            'taskkill /F /IM claude.exe /T',
                            shell=True,
                            capture_output=True,
                            encoding='utf-8',
                            errors='replace',
                            timeout=30
                        )
                        self.console.print("[green]Orphan processes killed.[/green]")
        except Exception:
            pass

    def _switch_business_type(self):
        """Switch to a different business type or create a new one."""
        business_types = self.bt_repo.get_all()
        selected = 0
        # Options: all business types + create new + remove
        option_count = len(business_types) + 2

        while True:
            clear_screen(self.console)
            self._show_header()

            self.console.print(Panel("Switch Business Type", box=box.ROUNDED))
            self.console.print()

            # Build menu table
            table = Table(show_header=False, box=None, padding=(0, 1))
            table.add_column("Key", width=5)
            table.add_column("Name", width=25)
            table.add_column("Stats", width=30)

            for i, bt in enumerate(business_types):
                stats = self.bt_repo.get_stats(bt.name)
                marker = " ◄" if bt.name == self.current_business_type.name else ""
                name = f"{bt.display_name}{marker}"
                stats_str = f"New: {stats.get('new', 0)}  Sold: {stats.get('sold', 0)}  Total: {stats.get('total', 0)}"

                if i == selected:
                    table.add_row(
                        f"[black on bright_cyan]\\[{i+1}][/black on bright_cyan]",
                        f"[black on bright_cyan]{name}[/black on bright_cyan]",
                        f"[black on bright_cyan]{stats_str}[/black on bright_cyan]"
                    )
                else:
                    table.add_row(f"[cyan]\\[{i+1}][/cyan]", name, f"[dim]{stats_str}[/dim]")

            # Create new option
            create_idx = len(business_types)
            if selected == create_idx:
                table.add_row(
                    f"[black on bright_cyan]\\[C][/black on bright_cyan]",
                    f"[black on bright_cyan]Create new...[/black on bright_cyan]",
                    ""
                )
            else:
                table.add_row(f"[cyan]\\[C][/cyan]", "Create new...", "")

            # Remove option
            remove_idx = len(business_types) + 1
            if selected == remove_idx:
                table.add_row(
                    f"[white on red]\\[R][/white on red]",
                    f"[white on red]Remove business type...[/white on red]",
                    ""
                )
            else:
                table.add_row(f"[red]\\[R][/red]", "[red]Remove business type...[/red]", "")

            self.console.print(table)
            self.console.print()
            self.console.print("[dim]↑/↓ to move, Enter to select, Esc to cancel[/dim]")

            key = self._get_keypress()

            if key == 'escape':
                return
            elif key == 'up':
                selected = (selected - 1) % option_count
            elif key == 'down':
                selected = (selected + 1) % option_count
            elif key == 'enter':
                if selected < len(business_types):
                    bt = business_types[selected]
                    self._current_business_type = bt
                    self.config.current_business_type = bt.name
                    self.console.print(f"\n[green]Switched to {bt.display_name}[/green]")
                    return
                elif selected == create_idx:
                    self._create_business_type()
                    return
                elif selected == remove_idx:
                    self._remove_business_type()
                    return
            elif key == 'c':
                selected = create_idx
            elif key == 'r':
                selected = remove_idx
            elif key.isdigit() and 1 <= int(key) <= len(business_types):
                selected = int(key) - 1

    def _create_business_type(self):
        """Create a new business type."""
        clear_screen(self.console)
        self._show_header()

        self.console.print(Panel("Create New Business Type", box=box.ROUNDED))
        self.console.print()

        name = Prompt.ask("Business type name (e.g., 'painter', 'cleaner')")
        if not name:
            return

        # Sanitize name
        name_clean = name.lower().replace(' ', '_').replace('-', '_')
        display_name = name.title()

        # Check if exists
        existing = self.bt_repo.get_by_name(name_clean)
        if existing:
            self.console.print(f"[red]Business type '{name_clean}' already exists.[/red]")
            return

        # Create database tables
        self.schema.create_business_type(name_clean, display_name)
        self.console.print(f"\n[green]Created business type: {display_name}[/green]")

        # Prompt to generate master template
        if self.setup_manager and Confirm.ask("Generate master template for this business type?", default=True):
            self.console.print()
            success = self.setup_manager.initialize_business_type(
                business_type=name_clean,
                console=self.console,
            )

            if success:
                self.console.print("[green]Master template ready![/green]")
            else:
                self.console.print("[yellow]Master template generation incomplete.[/yellow]")

        # Ask to switch
        if Confirm.ask(f"Switch to {display_name} now?"):
            bt = self.bt_repo.get_by_name(name_clean)
            self._current_business_type = bt
            self.config.current_business_type = name_clean
            self.console.print(f"[green]Switched to {display_name}[/green]")

    def _remove_business_type(self):
        """Remove a business type and all its data."""
        business_types = self.bt_repo.get_all()

        if len(business_types) <= 1:
            self.console.print("[yellow]Cannot remove the last business type.[/yellow]")
            Prompt.ask("Press Enter to continue")
            return

        selected = 0
        option_count = len(business_types)

        while True:
            clear_screen(self.console)
            self._show_header()

            self.console.print(Panel("[red]Remove Business Type[/red]", box=box.ROUNDED))
            self.console.print()

            # Build menu table
            table = Table(show_header=False, box=None, padding=(0, 1))
            table.add_column("Key", width=5)
            table.add_column("Name", width=25)
            table.add_column("Stats", width=20)

            for i, bt in enumerate(business_types):
                stats = self.bt_repo.get_stats(bt.name)
                marker = " (current)" if bt.name == self.current_business_type.name else ""
                name = f"{bt.display_name}{marker}"
                stats_str = f"{stats.get('total', 0)} leads"

                if i == selected:
                    table.add_row(
                        f"[white on red]\\[{i+1}][/white on red]",
                        f"[white on red]{name}[/white on red]",
                        f"[white on red]{stats_str}[/white on red]"
                    )
                else:
                    table.add_row(f"[red]\\[{i+1}][/red]", name, f"[dim]{stats_str}[/dim]")

            self.console.print(table)
            self.console.print()
            self.console.print("[dim]↑/↓ to move, Enter to select, Esc to cancel[/dim]")

            key = self._get_keypress()

            if key == 'escape':
                return
            elif key == 'up':
                selected = (selected - 1) % option_count
            elif key == 'down':
                selected = (selected + 1) % option_count
            elif key == 'enter':
                bt = business_types[selected]
                stats = self.bt_repo.get_stats(bt.name)
                total = stats.get('total', 0)

                self.console.print(f"\n[red]Warning:[/red] This will permanently delete [yellow]{bt.display_name}[/yellow] and all [bright_cyan]{total}[/bright_cyan] leads.")
                if not Confirm.ask("Are you sure?", default=False):
                    return

                # If removing current business type, switch to another first
                if bt.name == self.current_business_type.name:
                    other = next(b for b in business_types if b.name != bt.name)
                    self._current_business_type = other
                    self.config.current_business_type = other.name

                # Remove the business type
                self.schema.remove_business_type(bt.name)
                self.console.print(f"[green]Removed {bt.display_name}.[/green]")
                return
            elif key.isdigit() and 1 <= int(key) <= len(business_types):
                selected = int(key) - 1

    def _prompt_create_first_business_type(self):
        """Prompt user to create their first business type."""
        clear_screen(self.console)
        self.console.print(Panel(
            "[cyan]Welcome to Magnum![/cyan]\n\n"
            "No business types found. Let's create your first one.",
            box=box.ROUNDED
        ))
        self.console.print()
        self._create_business_type()

    def _check_payment_mismatches(self):
        """Sync with Stripe and check for leads with payments but not marked as sold."""
        try:
            import stripe
            import yaml
            import time

            # Load Stripe API key
            with open('config.yaml') as f:
                config = yaml.safe_load(f)
            api_key = config.get('stripe', {}).get('api_key')
            if not api_key or api_key == 'sk_test_your_stripe_api_key_here':
                return

            stripe.api_key = api_key

            # First, sync recent payments from Stripe (in case webhooks were missed)
            self._sync_stripe_payments(stripe)

            # Check all business types for mismatches
            business_types = self.bt_repo.get_all()
            mismatches = []

            for bt in business_types:
                # Find leads that paid (setup fee or subscription) but not marked as sold
                rows = self.db.fetchall(f"""
                    SELECT id, business_name, stripe_subscription_id, status, setup_fee_paid
                    FROM leads_{bt.name}
                    WHERE status != 'sold'
                      AND (stripe_subscription_id IS NOT NULL OR setup_fee_paid = 1)
                """)

                for row in rows:
                    # If they have subscription, verify with Stripe
                    if row['stripe_subscription_id']:
                        try:
                            sub = stripe.Subscription.retrieve(row['stripe_subscription_id'])
                            stripe_status = sub.status
                        except:
                            stripe_status = 'unknown'
                    else:
                        stripe_status = 'setup fee paid'

                    mismatches.append({
                        'business_type': bt.name,
                        'lead_id': row['id'],
                        'business_name': row['business_name'],
                        'stripe_status': stripe_status,
                        'current_status': row['status']
                    })

            if mismatches:
                self.console.print()
                self.console.print(Panel(
                    f"[yellow]⚠ Found {len(mismatches)} paid customer(s) not marked as sold![/yellow]\n\n"
                    f"[white]Please mark as sold in the Seller menu to properly retire the variant.[/white]",
                    box=box.ROUNDED
                ))
                for m in mismatches:
                    self.console.print(f"  • {m['business_name']} (Stripe: {m['stripe_status']}, Local: {m['current_status']})")
                Prompt.ask("\nPress Enter to continue")

        except Exception as e:
            # Silently fail - don't block menu if Stripe check fails
            pass

    def _sync_stripe_payments(self, stripe):
        """Sync recent completed checkout sessions from Stripe to catch missed webhooks."""
        import time
        from ..database.repository import LeadRepository

        try:
            # Get checkout sessions from last 7 days
            seven_days_ago = int(time.time()) - (7 * 24 * 60 * 60)

            sessions = stripe.checkout.Session.list(
                limit=100,
                created={'gte': seven_days_ago},
            )

            synced_count = 0
            for session in sessions.data:
                # Only process completed sessions
                if session.status != 'complete':
                    continue

                metadata = session.metadata or {}
                lead_id = metadata.get('lead_id')
                business_type = metadata.get('business_type')
                payment_link_id = getattr(session, 'payment_link', None)
                payment_link_url = None

                # Try to backfill metadata from the payment link (standard or discount)
                if payment_link_id:
                    try:
                        payment_link = stripe.PaymentLink.retrieve(payment_link_id)
                        payment_link_url = payment_link.url
                        if not lead_id:
                            link_metadata = dict(payment_link.metadata) if payment_link.metadata else {}
                            lead_id = link_metadata.get('lead_id')
                            business_type = link_metadata.get('business_type')
                    except Exception:
                        pass

                # If still missing, try to resolve by payment link URL across business types
                if (not lead_id or not business_type) and payment_link_url:
                    for bt in self.bt_repo.get_all():
                        lead_repo = LeadRepository(self.db, bt.name)
                        lead = lead_repo.get_lead_by_payment_link(payment_link_url)
                        if lead:
                            lead_id = lead.id
                            business_type = bt.name
                            break

                if not lead_id or not business_type:
                    continue

                try:
                    lead_id = int(lead_id)
                except (ValueError, TypeError):
                    continue

                # Check if this lead exists and needs updating
                lead_repo = LeadRepository(self.db, business_type)
                lead = lead_repo.get_by_id(lead_id)

                if not lead:
                    continue

                customer_id = session.customer
                subscription_id = session.subscription

                # Skip if already marked as paid and subscription linkage is already present
                if lead.setup_fee_paid and lead.stripe_customer_id and (not subscription_id or lead.stripe_subscription_id):
                    continue

                lead_repo.update_payment_status(
                    lead_id=lead_id,
                    customer_id=customer_id,
                    subscription_id=subscription_id,
                    setup_fee_paid=True
                )
                synced_count += 1

            if synced_count > 0:
                self.console.print(f"[green]Synced {synced_count} payment(s) from Stripe[/green]")

        except Exception:
            # Silently fail - this is a best-effort sync
            pass

    def _get_keypress(self) -> str:
        """Get a single keypress, returning arrow keys and special keys."""
        try:
            import msvcrt
            import time
            key = msvcrt.getch()
            # Escape key or ANSI escape sequence (arrow keys in some terminals)
            if key == b'\x1b':
                time.sleep(0.005)
                if msvcrt.kbhit():
                    key2 = msvcrt.getch()
                    if key2 == b'[':
                        key3 = msvcrt.getch()
                        if key3 == b'A': return 'up'
                        elif key3 == b'B': return 'down'
                        elif key3 == b'C': return 'right'
                        elif key3 == b'D': return 'left'
                        return ''
                return 'escape'
            if key == b'\r':  # Enter
                return 'enter'
            if key in (b'\xe0', b'\x00'):  # Arrow keys
                key2 = msvcrt.getch()
                if key2 == b'H':
                    return 'up'
                elif key2 == b'P':
                    return 'down'
                elif key2 == b'K':
                    return 'left'
                elif key2 == b'M':
                    return 'right'
                return ''
            return key.decode('utf-8', errors='ignore').lower()
        except ImportError:
            return input().strip().lower()

    def run(self):
        """Run the main menu loop."""
        # Flush any leftover input
        try:
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getch()
        except ImportError:
            pass

        # Check if we need to create a business type first
        if not self.current_business_type:
            self._prompt_create_first_business_type()
            if not self.current_business_type:
                self.console.print("\n[yellow]No business type created. Exiting.[/yellow]")
                return

        # Check for payment mismatches on startup
        self._check_payment_mismatches()

        selected = 0
        menu_size = 11
        esc_pressed = False

        while True:
            self._flush_input()  # Clear any buffered keypresses
            self.show(selected)
            self.console.print()
            if esc_pressed:
                self.console.print("[yellow]Press Esc again to quit, or any key to cancel[/yellow]")
            else:
                self.console.print("[dim]↑/↓ to move, Enter to select, Esc to quit[/dim]")

            key = self._get_keypress()

            # Handle escape confirmation
            if esc_pressed:
                if key == 'escape':
                    break  # Quit
                else:
                    esc_pressed = False
                    continue

            if key == 'escape':
                esc_pressed = True
                continue

            if key == 'up':
                selected = (selected - 1) % menu_size
            elif key == 'down':
                selected = (selected + 1) % menu_size
            elif key == 'enter':
                self.handle_input(str(selected + 1))
            elif key in ('1', '2', '3', '4', '5', '6', '7', '8', '9'):
                # Select option; require Enter to execute
                selected = int(key) - 1
            elif key == '0':
                # Use 0 as shortcut for option 10 (select only)
                selected = 9

        self._cleanup_spawned_processes()
        self.console.print("\n[cyan]Goodbye![/cyan]\n")

    def _cleanup_spawned_processes(self):
        """Terminate any spawned editor processes."""
        for proc in self._spawned_processes:
            try:
                if proc.poll() is None:  # Still running
                    proc.terminate()
                    proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
        self._spawned_processes.clear()
