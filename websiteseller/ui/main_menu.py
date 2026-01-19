"""Main menu interface for WebsiteSeller."""

from pathlib import Path
from typing import Optional, Callable

from rich.console import Console
from rich.prompt import Prompt, Confirm
from rich.panel import Panel
from rich.table import Table
from rich import box
import questionary

from ..core.config import Config
from ..database.connection import DatabaseConnection
from ..database.schema import SchemaManager
from ..database.repository import LeadRepository, BusinessTypeRepository, DemoRepository, PhotoRepository
from ..database.models import BusinessType
from .components import create_header, clear_screen, create_stats_table


class MainMenu:
    """Interactive main menu for the application."""

    def __init__(self, config: Config, db: DatabaseConnection):
        self.config = config
        self.db = db
        self.console = Console()
        self.schema = SchemaManager(db)
        self.bt_repo = BusinessTypeRepository(db)
        self._current_business_type: Optional[BusinessType] = None

        # Callbacks for menu actions
        self._start_selling_callback: Optional[Callable] = None
        self._view_follow_ups_callback: Optional[Callable] = None
        self._check_imports_callback: Optional[Callable] = None
        self._clear_import_history_callback: Optional[Callable] = None
        self._clear_demos_callback: Optional[Callable] = None

    def set_callbacks(
        self,
        start_selling: Callable = None,
        view_follow_ups: Callable = None,
        check_imports: Callable = None,
        clear_import_history: Callable = None,
        clear_demos: Callable = None
    ):
        """Set callback functions for menu actions."""
        self._start_selling_callback = start_selling
        self._view_follow_ups_callback = view_follow_ups
        self._check_imports_callback = check_imports
        self._clear_import_history_callback = clear_import_history
        self._clear_demos_callback = clear_demos

    @property
    def current_business_type(self) -> BusinessType:
        """Get the current business type."""
        if not self._current_business_type:
            bt = self.bt_repo.get_by_name(self.config.current_business_type)
            if not bt:
                # Default to plumber if saved type doesn't exist
                bt = self.bt_repo.get_by_name('plumber')
            self._current_business_type = bt
        return self._current_business_type

    def _get_stats(self) -> dict:
        """Get stats for current business type."""
        return self.bt_repo.get_stats(self.current_business_type.name)

    def _show_header(self):
        """Display the application header."""
        header = create_header(self.current_business_type.display_name)
        self.console.print(header)
        self.console.print()

    def _show_menu_options(self, selected: int = 0):
        """Display the main menu options with highlight."""
        table = Table(show_header=False, box=None, padding=(0, 1))
        table.add_column("Key", width=5)
        table.add_column("Action")

        options = [
            "Start selling",
            "View follow-ups",
            "Switch business type",
            "Check for new leads",
            "Clear all data for the current business type",
        ]
        for i, opt in enumerate(options):
            num = i + 1
            if i == selected:
                table.add_row(f"[black on bright_cyan]\\[{num}][/black on bright_cyan]", f"[black on bright_cyan]{opt}[/black on bright_cyan]")
            else:
                table.add_row(f"[cyan]\\[{num}][/cyan]", f"{opt}")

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
            self.console.print("[dim]No leads yet. Drop a CSV file into the [cyan]leads/[/cyan] folder and use [cyan][4] Check for new leads[/cyan].[/dim]")
            self.console.print()
        self.console.print(create_stats_table(stats))
        self.console.print()

    def handle_input(self, choice: str) -> None:
        """Handle menu input."""
        if choice == '1':
            self._start_selling()
        elif choice == '2':
            self._view_follow_ups()
        elif choice == '3':
            self._switch_business_type()
        elif choice == '4':
            self._check_imports()
        elif choice == '5':
            self._clear_data()

    def _start_selling(self):
        """Start sales mode."""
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

    def _check_imports(self):
        """Check for new CSV files to import."""
        if self._check_imports_callback:
            self._check_imports_callback()
        else:
            self.console.print("[yellow]Import checking not configured.[/yellow]")

    def _clear_data(self):
        """Clear all leads for the current business type."""
        bt = self.current_business_type
        stats = self._get_stats()
        total = stats.get('total', 0)

        if total == 0:
            self.console.print(f"\n[yellow]No data to clear for {bt.display_name}.[/yellow]")
            return

        # Get counts for demos and photos
        demo_repo = DemoRepository(self.db, bt.name)
        photo_repo = PhotoRepository(self.db, bt.name)
        demo_count = demo_repo.count_all()
        photo_count = photo_repo.count_all()

        self.console.print(f"\n[red]Warning:[/red] This will delete for [yellow]{bt.display_name}[/yellow]:")
        self.console.print(f"  - [cyan]{total}[/cyan] leads")
        self.console.print(f"  - [cyan]{demo_count}[/cyan] demos")
        self.console.print(f"  - [cyan]{photo_count}[/cyan] photos")
        if Confirm.ask("Are you sure?", default=False):
            # Clear demos first (has foreign key to leads)
            if self._clear_demos_callback:
                self._clear_demos_callback(bt.name)
            # Clear import history so CSV files can be re-imported
            if self._clear_import_history_callback:
                self._clear_import_history_callback(bt.name)
            # Delete leads last (after clearing related data)
            lead_repo = LeadRepository(self.db, bt.name)
            lead_repo.delete_all()
            self.console.print(f"[green]Cleared all data for {bt.display_name}.[/green]")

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

        # Create
        self.schema.create_business_type(name_clean, display_name)
        self.console.print(f"\n[green]Created business type: {display_name}[/green]")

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

    def _get_keypress(self) -> str:
        """Get a single keypress, returning arrow keys and special keys."""
        try:
            import msvcrt
            key = msvcrt.getch()
            if key == b'\x1b':  # Escape
                return 'escape'
            if key == b'\r':  # Enter
                return 'enter'
            if key in (b'\xe0', b'\x00'):  # Arrow keys
                key2 = msvcrt.getch()
                if key2 == b'H':
                    return 'up'
                elif key2 == b'P':
                    return 'down'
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

        selected = 0
        menu_size = 5
        esc_pressed = False

        while True:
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
            elif key in ('1', '2', '3', '4', '5'):
                selected = int(key) - 1  # Just highlight, don't execute
            # Other keys ignored

        self.console.print("\n[cyan]Goodbye![/cyan]\n")
