"""Business type setup tracking and initialization."""

import time
import logging
from pathlib import Path
from typing import Optional, Tuple

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn
from rich.prompt import Prompt, Confirm
from rich.table import Table

from ..database.connection import DatabaseConnection
from ..database.repository import (
    SetupStatusRepository,
    VariantGenerationQueueRepository,
    TemplateVariantRepository,
)
from ..agents.claude_runner import (
    generate_master_template_manual,
    validate_template,
    get_agents_md_content,
)
from ..agents.process_manager import run_claude_with_tracking
from ..utils import open_in_browser

logger = logging.getLogger(__name__)


def count_non_retired_variants(variant_repo: TemplateVariantRepository) -> int:
    """Count all non-retired variants (available + in_use)."""
    stats = variant_repo.count_by_status()
    return stats.get('available', 0) + stats.get('in_use', 0)


class BusinessTypeSetup:
    """Manages business type setup and initialization."""

    DEFAULT_VARIANT_COUNT = 10  # Number of variants to generate per business type
    MIN_VARIANTS_FOR_SALES = 10  # Minimum variants needed before sales mode

    def __init__(
        self,
        db: DatabaseConnection,
        templates_dir: Path,
    ):
        self.db = db
        self.templates_dir = templates_dir
        self.setup_repo = SetupStatusRepository(db)
        self.queue_repo = VariantGenerationQueueRepository(db)

    def is_ready_for_sales(self, business_type: str) -> bool:
        """Check if a business type is ready for sales mode."""
        return self.setup_repo.is_ready_for_sales(business_type)

    def get_progress(self, business_type: str) -> Tuple[int, int]:
        """Get (completed, total) variant generation progress."""
        return self.setup_repo.get_progress(business_type)

    def has_variants(self, business_type: str) -> bool:
        """Check if a business type has any non-retired variants."""
        variant_repo = TemplateVariantRepository(self.db, business_type)
        return count_non_retired_variants(variant_repo) > 0

    def has_enough_variants(self, business_type: str, min_count: int = None) -> bool:
        """Check if a business type has enough non-retired variants for sales."""
        if min_count is None:
            min_count = self.MIN_VARIANTS_FOR_SALES
        variant_repo = TemplateVariantRepository(self.db, business_type)
        return count_non_retired_variants(variant_repo) >= min_count

    def get_variant_count(self, business_type: str) -> int:
        """Get the number of non-retired variants for a business type."""
        variant_repo = TemplateVariantRepository(self.db, business_type)
        return count_non_retired_variants(variant_repo)

    def initialize_business_type(
        self,
        business_type: str,
        variant_count: int = DEFAULT_VARIANT_COUNT,
        console: Optional[Console] = None,
    ) -> bool:
        """
        Initialize a business type with master template and queue variants.

        Args:
            business_type: The business type to initialize
            variant_count: Number of variants to generate
            console: Optional console for progress display

        Returns:
            True if initialization started successfully
        """
        from rich.prompt import Prompt
        from rich.panel import Panel
        from rich.syntax import Syntax

        # Get or create setup status
        status = self.setup_repo.get_or_create(business_type)

        # Check if master template needs generation (database AND file must exist)
        master_dir = self.templates_dir / business_type / "_master"
        index_exists = (master_dir / "index.html").exists() or (master_dir / "index.html.j2").exists()

        if status.master_template_generated and index_exists:
            if console:
                console.print(f"[dim]Master template already generated at: {status.master_template_path}[/dim]")
                console.print("[dim]To regenerate, reset the database or delete the setup status.[/dim]")
            return True

        if not status.master_template_generated or not index_exists:
            # Get the directory and prompt for manual generation
            master_dir, prompt = generate_master_template_manual(
                business_type=business_type,
                output_dir=self.templates_dir,
            )

            if console:
                import subprocess
                import os
                import threading
                import time as time_module

                console.print()
                console.print("[bold cyan]═══ MASTER TEMPLATE GENERATION ═══[/bold cyan]")
                console.print()
                console.print(f"[yellow]Directory:[/yellow] [white]{master_dir}[/white]")
                console.print()
                console.print("[bold yellow]⚠ WARNING: This may take up to 20 minutes![/bold yellow]")
                console.print("[dim]Claude will research websites, design the template, and write the code.[/dim]")
                console.print()
                console.print("[cyan]Running Claude to generate template...[/cyan]")
                console.print()

                # Timer display
                start_time = time_module.time()
                stop_timer = threading.Event()

                def show_timer():
                    stop_timer.wait(1)  # wait 1 second before first print
                    while not stop_timer.is_set():
                        elapsed = int(time_module.time() - start_time)
                        mins, secs = divmod(elapsed, 60)
                        print(f"\r[Elapsed: {mins:02d}:{secs:02d}]", end="", flush=True)
                        stop_timer.wait(1)

                timer_thread = threading.Thread(target=show_timer, daemon=True)
                timer_thread.start()

                try:
                    # Run Claude headlessly with --print flag, capture output
                    # Use run_claude_with_tracking for proper process cleanup on exit
                    # Use -p - to read prompt from stdin (avoids command line length limits on Windows)
                    cmd = 'claude --dangerously-skip-permissions --print -p -'
                    result = run_claude_with_tracking(
                        cmd=cmd,
                        cwd=str(master_dir),
                        timeout=1800,  # 30 minutes for master template
                        input_text=prompt,
                    )
                finally:
                    # Stop timer
                    stop_timer.set()
                    timer_thread.join(timeout=1)

                # Show final time
                elapsed = int(time_module.time() - start_time)
                mins, secs = divmod(elapsed, 60)
                print("\n")  # two newlines for blank line after elapsed timer
                console.print(f"[green]Completed in {mins:02d}:{secs:02d}[/green]")

                # Print Claude's output
                if result.stdout:
                    console.print()
                    console.print(result.stdout.strip())
                if result.returncode != 0:
                    console.print(f"[red]Claude exited with code {result.returncode}[/red]")
                    if result.stderr:
                        console.print(f"[red]{result.stderr}[/red]")
                console.print()

                # Validate the generated template
                is_valid, errors = validate_template(master_dir)

                if not is_valid:
                    console.print(f"[red]Template validation failed:[/red]")
                    for error in errors:
                        console.print(f"  [red]• {error}[/red]")
                    console.print()
                    console.print("[yellow]Please fix the issues and try again, or regenerate.[/yellow]")
                    return False

                # Template generated and validated - create guidance files for future editing
                # AGENTS.md for Codex, CLAUDE.md for Claude
                guidance_content = get_agents_md_content(business_type)
                (master_dir / "AGENTS.md").write_text(guidance_content, encoding='utf-8')
                (master_dir / "CLAUDE.md").write_text(guidance_content, encoding='utf-8')

                # Template generated - ask user what to do next
                console.print(f"[green]✓ Master template validated successfully![/green]")
                console.print()

                # Loop for review/regenerate cycle
                import msvcrt

                def get_keypress():
                    """Get a single keypress."""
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

                def clear_screen():
                    """Clear the console screen."""
                    console.clear()

                options = [
                    "View template in browser",
                    "Regenerate - create a new template",
                    "Edit with Codex - make changes to template",
                    "Edit prompt - modify the generation prompt",
                    "Delete template",
                    "Confirm - save and continue",
                ]
                selected = 5  # Default to Confirm
                menu_size = len(options)

                while True:
                    clear_screen()
                    console.print()
                    console.print(f"[green]Master template at:[/green] {master_dir}")
                    console.print()
                    console.print("[cyan]What would you like to do?[/cyan]")
                    console.print()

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

                    console.print(table)
                    console.print()
                    console.print("[dim]↑/↓ to move, Enter to select, Esc to cancel[/dim]")

                    key = get_keypress()

                    if key == 'escape':
                        return False
                    elif key == 'up':
                        selected = (selected - 1) % menu_size
                    elif key == 'down':
                        selected = (selected + 1) % menu_size
                    elif key in ('1', '2', '3', '4', '5', '6'):
                        selected = int(key) - 1
                    elif key == 'enter':
                        if selected == 0:
                            # View template in browser
                            index_path = master_dir / "index.html"
                            if not index_path.exists():
                                index_path = master_dir / "index.html.j2"
                            if index_path.exists():
                                open_in_browser(f"file://{index_path}")
                                console.print("[dim]Opened template in browser.[/dim]")
                            continue
                        elif selected == 1:
                            # Regenerate - delete and restart
                            if Confirm.ask("Delete existing template and regenerate?", default=False):
                                for f in master_dir.iterdir():
                                    if f.is_file() and f.name != "PROMPT.txt":
                                        f.unlink()
                                console.print("[yellow]Regenerating template...[/yellow]")
                                console.print()
                                # Recurse to regenerate
                                return self.initialize_business_type(business_type, variant_count, console)
                            continue
                        elif selected == 2:
                            # Edit with Codex - open headed agent in new window
                            subprocess.Popen(
                                ["cmd", "/k", "codex", "--search"],
                                cwd=str(master_dir),
                                creationflags=subprocess.CREATE_NEW_CONSOLE
                            )
                            console.print("[green]Opened Codex editor in new window[/green]")
                            console.print()
                            Prompt.ask("[cyan]Press Enter when done editing[/cyan]")
                            console.print()
                            # Loop back to view/confirm
                            continue
                        elif selected == 3:
                            # Edit prompt - open PROMPT.txt in nano (new window)
                            from ..agents.claude_runner import ensure_prompt_file, get_prompt_file_path
                            ensure_prompt_file(business_type, master_dir)
                            prompt_path = get_prompt_file_path(master_dir)
                            nano_path = r"C:\Program Files\Git\usr\bin\nano.exe"
                            subprocess.Popen(
                                ["cmd", "/k", nano_path, str(prompt_path)],
                                creationflags=subprocess.CREATE_NEW_CONSOLE
                            )
                            console.print("[green]Opened prompt file in new window[/green]")
                            console.print()
                            Prompt.ask("[cyan]Press Enter when done editing[/cyan]")
                            console.print()
                            console.print("[dim]Use Regenerate to apply the new prompt.[/dim]")
                            continue
                        elif selected == 4:
                            # Delete template
                            if Confirm.ask("Delete the master template?", default=False):
                                for f in master_dir.iterdir():
                                    if f.is_file():
                                        f.unlink()
                                console.print("[yellow]Template deleted.[/yellow]")
                                return False
                            continue
                        elif selected == 5:
                            # Confirm - save and continue
                            self.setup_repo.set_master_generated(business_type, str(master_dir))
                            console.print("[green]Template confirmed and saved![/green]")
                            break
            else:
                # No console - just create directory and return
                logger.info(f"Master template directory created at {master_dir}")
                return False

        # Queue variant generation jobs if needed
        # Check actual pending jobs in queue, not just the counter
        pending_jobs = self.queue_repo.get_pending_count(business_type)
        variant_repo = TemplateVariantRepository(self.db, business_type)
        existing_variants = count_non_retired_variants(variant_repo)

        print(f"[Setup] Checking variant queue: {existing_variants} existing, {pending_jobs} pending, need {variant_count}")

        # Queue jobs if we don't have enough variants and no pending jobs
        if existing_variants < variant_count and pending_jobs == 0:
            if console:
                console.print(f"[cyan]Queueing {variant_count} variants for generation...[/cyan]")

            # Create variant jobs with simple naming
            jobs = [(f"variant_{i+1}", 0) for i in range(variant_count)]
            self.queue_repo.enqueue_batch(business_type, jobs)
            self.setup_repo.set_variants_queued(business_type, variant_count)

            if console:
                console.print(f"[green]Queued {variant_count} variants for background generation[/green]")
        elif pending_jobs > 0 and console:
            console.print(f"[dim]{pending_jobs} variant jobs already in queue[/dim]")

        return True

    def wait_for_initial_variants(
        self,
        business_type: str,
        min_variants: int = MIN_VARIANTS_FOR_SALES,
        timeout: float = 300.0,
        console: Optional[Console] = None,
    ) -> bool:
        """
        Block until minimum variants are available or timeout.

        Args:
            business_type: The business type to wait for
            min_variants: Minimum number of variants needed
            timeout: Maximum wait time in seconds
            console: Optional console for progress display

        Returns:
            True if minimum variants are available
        """
        variant_repo = TemplateVariantRepository(self.db, business_type)
        start_time = time.time()

        if console:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
                console=console,
            ) as progress:
                task = progress.add_task(
                    f"[cyan]Generating variants...",
                    total=min_variants,
                )

                while time.time() - start_time < timeout:
                    available = count_non_retired_variants(variant_repo)
                    progress.update(task, completed=min(available, min_variants))

                    if available >= min_variants:
                        progress.update(task, description="[green]Variants ready!")
                        return True

                    time.sleep(2.0)  # Poll every 2 seconds

                progress.update(task, description="[yellow]Timeout waiting for variants")
                return False
        else:
            while time.time() - start_time < timeout:
                available = count_non_retired_variants(variant_repo)
                if available >= min_variants:
                    return True
                time.sleep(2.0)
            return False


def check_variants_available(
    db: DatabaseConnection,
    business_type: str,
    console: Console,
    timeout: float = 60.0,
) -> bool:
    """
    Check if variants are available, wait with UI if not.

    Args:
        db: Database connection
        business_type: Business type to check
        console: Console for output
        timeout: Maximum wait time

    Returns:
        True if variants are available
    """
    variant_repo = TemplateVariantRepository(db, business_type)
    available = count_non_retired_variants(variant_repo)

    if available > 0:
        return True

    # No variants, show waiting UI
    console.print("[yellow]No template variants available. Waiting for generation...[/yellow]")

    start_time = time.time()
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("[cyan]Waiting for variants...", total=None)

        while time.time() - start_time < timeout:
            available = count_non_retired_variants(variant_repo)
            if available > 0:
                progress.update(task, description=f"[green]{available} variants available!")
                return True
            time.sleep(2.0)

        progress.update(task, description="[red]Timeout waiting for variants")
        return False
