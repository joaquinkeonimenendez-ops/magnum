"""Sales mode interface for WebsiteSeller."""

import webbrowser
import subprocess
import os
import requests
from typing import Optional, List
from pathlib import Path

from rich.console import Console
from rich.prompt import Prompt
from rich.panel import Panel
from rich.table import Table
from rich import box

from ..database.connection import DatabaseConnection
from ..database.repository import (
    LeadRepository,
    DemoRepository,
    TemplateVariantRepository,
    VariantGenerationQueueRepository,
)
from ..database.models import Lead, LeadStatus, BusinessType
from ..leads.status import StatusManager
from .components import create_lead_panel, create_shortcuts_panel, clear_screen
from ..variants.rotation import on_sale

try:
    import pyperclip
    HAS_CLIPBOARD = True
except ImportError:
    HAS_CLIPBOARD = False


class SalesMode:
    """Interactive sales mode for processing leads."""

    def __init__(
        self,
        db: DatabaseConnection,
        business_type: BusinessType,
        auto_reject_ignore_count: int = 3,
        demo_service=None,
        hosting_service=None,
        builder=None,
        variant_generator=None,
        discord_webhook_url: str = None,
        config=None
    ):
        self.db = db
        self.business_type = business_type
        self.auto_reject_ignore_count = auto_reject_ignore_count
        self.demo_service = demo_service
        self.hosting_service = hosting_service
        self.builder = builder
        self.variant_generator = variant_generator
        self.discord_webhook_url = discord_webhook_url
        self.config = config
        self.console = Console()

        self.lead_repo = LeadRepository(db, business_type.name)
        self.demo_repo = DemoRepository(db, business_type.name)
        self.variant_repo = TemplateVariantRepository(db, business_type.name)
        self.queue_repo = VariantGenerationQueueRepository(db)

        # Create enhanced StatusManager with variant lifecycle management
        self.status_manager = StatusManager(
            repository=self.lead_repo,
            variant_repo=self.variant_repo,
            demo_repo=self.demo_repo,
            queue_repo=self.queue_repo,
        )

        self.current_lead: Optional[Lead] = None
        self.current_position = 0
        self.current_index = 0
        self.pending_leads: list[Lead] = []
        self.total_pending = 0
        self.running = True
        self.selected_action = 0  # Currently highlighted action
        self._spawned_processes: List[subprocess.Popen] = []

    def _transform_url(self, url: Optional[str]) -> Optional[str]:
        """Transform demo URL using config override if set."""
        if self.config and url:
            return self.config.transform_demo_url(url)
        return url

    def _refresh_counts(self):
        """Refresh lead counts."""
        counts = self.lead_repo.count_by_status()
        self.total_pending = counts.get('new', 0)

    def _load_pending_leads(self):
        """Load pending leads for browsing."""
        self.pending_leads = self.lead_repo.get_all_pending()
        # Get actual total from database, not capped list length
        counts = self.lead_repo.count_by_status()
        self.total_pending = counts.get('new', 0) + counts.get('ignored', 0)
        if self.current_index >= len(self.pending_leads):
            self.current_index = max(0, len(self.pending_leads) - 1)

    def _get_next_lead(self) -> Optional[Lead]:
        """Get the next pending lead."""
        return self.lead_repo.get_next_pending()

    def _get_current_lead(self) -> Optional[Lead]:
        """Get the lead at current index."""
        if self.pending_leads and 0 <= self.current_index < len(self.pending_leads):
            return self.pending_leads[self.current_index]
        return None

    def _navigate(self, direction: int):
        """Navigate through leads. direction: -1 for previous, 1 for next."""
        if not self.pending_leads:
            return
        new_index = self.current_index + direction
        if 0 <= new_index < len(self.pending_leads):
            self.current_index = new_index
            self.current_lead = self.pending_leads[self.current_index]

    def _ensure_demo_ready(self, max_wait: float = 30.0):
        """Wait for buffer worker to create demo. Does NOT create demos itself to avoid race conditions."""
        import time

        if not self.current_lead:
            return

        # Already has demo URL
        if self.current_lead.demo_url:
            return

        # Poll for demo URL (buffer worker creates demos)
        wait_interval = 0.5
        waited = 0.0
        while waited < max_wait:
            fresh_lead = self.lead_repo.get_by_id(self.current_lead.id)
            if fresh_lead and fresh_lead.demo_url:
                self.current_lead.demo_url = fresh_lead.demo_url
                self.current_lead.demo_id = fresh_lead.demo_id
                return
            # Show waiting message on first wait
            if waited == 0:
                self.console.print("[dim]Generating demo...[/dim]", end="\r")
            time.sleep(wait_interval)
            waited += wait_interval

        # Buffer worker didn't finish - continue without demo, user can press [O] later
        self.console.print("[dim]Demo still generating. Press [O] to open when ready.[/dim]")

    def _display(self):
        """Display the current lead and controls."""
        clear_screen(self.console)

        # Refresh lead from database to get latest demo_url
        if self.current_lead:
            fresh_lead = self.lead_repo.get_by_id(self.current_lead.id)
            if fresh_lead:
                self.current_lead = fresh_lead

        if not self.current_lead:
            self.console.print(Panel(
                "[yellow]No more new leads![/yellow]\n\n"
                "All leads have been processed.\n"
                "Press Esc to go back.",
                title="Sales Mode",
                box=box.ROUNDED
            ))
            return

        # Get available variants count (all non-retired variants)
        available_variants = self.variant_repo.db.fetchone(f"""
            SELECT COUNT(*) as count FROM template_variants_{self.business_type.name}
            WHERE status = 'available'
        """)
        variant_count = available_variants['count'] if available_variants else 0

        # Check if variants are being generated
        generating_jobs = self.queue_repo.db.fetchone(f"""
            SELECT COUNT(*) as count FROM variant_generation_queue
            WHERE business_type = ? AND status IN ('pending', 'in_progress')
        """, (self.business_type.name,))
        is_generating = generating_jobs and generating_jobs['count'] > 0

        # Get the current variant being used (queue_position=1)
        current_variant = self.variant_repo.db.fetchone(f"""
            SELECT variant_name FROM template_variants_{self.business_type.name}
            WHERE queue_position = 1
        """)
        current_variant_name = current_variant['variant_name'] if current_variant else None

        # Get demo created_at for deployment status check
        demo_created_at = None
        if self.current_lead.demo_id:
            demo_row = self.demo_repo.db.fetchone(f"""
                SELECT created_at FROM demos_{self.business_type.name}
                WHERE id = ?
            """, (self.current_lead.demo_id,))
            if demo_row:
                demo_created_at = demo_row['created_at']

        lead_panel = create_lead_panel(
            self.current_lead,
            self.current_position,
            self.total_pending,
            self.business_type.display_name,
            available_variants=variant_count,
            current_variant_name=current_variant_name,
            is_generating=is_generating,
            demo_url_override=self._transform_url(self.current_lead.demo_url),
            demo_created_at=demo_created_at
        )

        # Check if demo is deployed (for enabling/disabling Open Demo button)
        self._is_demo_deployed = True
        if demo_created_at:
            try:
                from ..deploy.cloudflare import get_last_deploy_time
                from datetime import datetime
                created_str = demo_created_at.replace('T', ' ')[:19]
                demo_time = datetime.strptime(created_str, "%Y-%m-%d %H:%M:%S").timestamp()
                last_deploy = get_last_deploy_time()
                self._is_demo_deployed = demo_time <= last_deploy
            except (ValueError, ImportError):
                pass

        has_demo = bool(self.current_lead.demo_url)
        shortcuts_panel = create_shortcuts_panel(has_demo=has_demo, position=self.current_position, selected=self.selected_action, is_deployed=self._is_demo_deployed)

        self.console.print(lead_panel)
        self.console.print()
        self.console.print(shortcuts_panel)

    def _handle_sold(self):
        """Handle marking lead as sold."""
        notes = Prompt.ask("Notes (optional)", default="")
        if self.status_manager.mark_sold(self.current_lead.id, notes or None):
            self.console.print("[yellow]Marked as SOLD![/yellow]")

            # Trigger variant rotation if builder is available
            if self.builder:
                try:
                    self.console.print("[cyan]Processing variant rotation...[/cyan]")
                    on_sale(
                        db=self.db,
                        business_type=self.business_type.name,
                        lead=self.current_lead,
                        builder=self.builder,
                        variant_repo=self.variant_repo,
                        demo_repo=self.demo_repo,
                        lead_repo=self.lead_repo
                    )
                    self.console.print("[green]Variant rotation complete![/green]")

                    # Check if we need more variants (< 5 available)
                    self._ensure_minimum_variants()
                except Exception as e:
                    self.console.print(f"[red]Variant rotation failed: {e}[/red]")
        else:
            self.console.print("[red]Failed to update status.[/red]")

    def _ensure_minimum_variants(self, min_count: int = 10):
        """Ensure we have at least min_count available variants, queue generation if needed."""
        import re

        queue_repo = VariantGenerationQueueRepository(self.db)

        # Count available variants
        available = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM template_variants_{self.business_type.name}
            WHERE status = 'available'
        """)
        available_count = available['count'] if available else 0

        # Early exit if we already have enough available
        if available_count >= min_count:
            return

        # Count pending/in_progress jobs already in queue for THIS business type
        pending_count = queue_repo.get_pending_count(self.business_type.name)
        in_progress_count = queue_repo.get_in_progress_count_for_type(self.business_type.name)

        # Total expected = available + pending + in_progress
        total_expected = available_count + pending_count + in_progress_count

        if total_expected < min_count:
            needed = min_count - total_expected
            self.console.print(f"[yellow]Only {available_count}/10 variants available ({pending_count + in_progress_count} in queue). Queuing {needed} new variant(s)...[/yellow]")

            # Get max variant number from both DB and queue
            all_variants = self.db.fetchall(f"""
                SELECT variant_name FROM template_variants_{self.business_type.name}
            """)
            queued_variants = self.db.fetchall("""
                SELECT variant_name FROM variant_generation_queue
                WHERE business_type = ?
            """, (self.business_type.name,))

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
                    business_type=self.business_type.name,
                    variant_name=variant_name,
                    style_index=0
                )

            self.console.print(f"[green]Queued {needed} variant generation job(s)![/green]")

            # Start variant workers to process the queued jobs
            if self.variant_generator:
                self.variant_generator.start(self.business_type.name)
                self.console.print(f"[cyan]Started variant generation workers[/cyan]")

    def _handle_rejected(self):
        """Handle marking lead as rejected."""
        notes = Prompt.ask("Notes (optional)", default="")
        if self.status_manager.mark_rejected(self.current_lead.id, notes or None):
            self.console.print("[red]Marked as REJECTED.[/red]")
        else:
            self.console.print("[red]Failed to update status.[/red]")

    def _handle_later(self):
        """Handle moving to follow-up list."""
        notes = Prompt.ask("Notes (optional)", default="")

        if self.status_manager.mark_follow_up(self.current_lead.id, notes or None):
            self.console.print("[blue]Moved to follow-up list.[/blue]")
        else:
            self.console.print("[red]Failed to update status.[/red]")

    def _handle_ignored(self):
        """Handle marking as ignored, with auto-reject after threshold."""
        # Check if this will trigger auto-reject
        current_count = self.current_lead.ignore_count
        will_auto_reject = (current_count + 1) >= self.auto_reject_ignore_count

        if will_auto_reject:
            self.console.print(f"[red]This will AUTO-REJECT (ignored {current_count + 1} times)[/red]")
            notes = Prompt.ask("Notes (optional)", default="")
            reject_notes = f"Auto rejected - {notes}" if notes else "Auto rejected"
            self.lead_repo.mark_ignored(self.current_lead.id, notes or None)
            self.lead_repo.auto_reject(self.current_lead.id, reject_notes)
            self.console.print(f"[red]Auto-REJECTED.[/red]")
        else:
            notes = Prompt.ask("Notes (optional)", default="")
            new_count, _ = self.lead_repo.mark_ignored(self.current_lead.id, notes or None)
            remaining = self.auto_reject_ignore_count - new_count
            self.console.print(
                f"[grey70]Marked as IGNORED ({new_count}x). "
                f"Will auto-reject after {remaining} more ignore(s).[/grey70]"
            )
            # Reload leads so ignored item moves to end of queue
            self._load_pending_leads()
            self.current_lead = self._get_current_lead()

    def _boost_lead_priority(self):
        """Move lead to queue position 1 (position 11, first after buffer)."""
        self.lead_repo.move_to_queue_position(self.current_lead.id, queue_position=1)
        self._load_pending_leads()
        # Jump to position 11 (index 10) where the boosted lead now is
        self.current_index = min(10, len(self.pending_leads) - 1)
        self.current_lead = self._get_current_lead()

    def _handle_open_demo(self):
        """Open demo URL in browser."""
        if not getattr(self, '_is_demo_deployed', True):
            self.console.print("[yellow]Demo is still deploying... please wait.[/yellow]")
            return
        if self.current_lead.demo_url:
            url = self._transform_url(self.current_lead.demo_url)
            self.console.print(f"[cyan]Opening {url}[/cyan]")
            webbrowser.open(url)

    def _handle_edit_with_codex(self):
        """Spawn Codex CLI in the demo's directory."""
        if not self.current_lead.demo_id:
            self.console.print("[yellow]No demo available for this lead.[/yellow]")
            return

        demo = self.demo_repo.get_by_id(self.current_lead.demo_id)
        if not demo or not demo.output_folder:
            self.console.print("[yellow]Demo folder not found.[/yellow]")
            return

        demo_path = Path(demo.output_folder)
        if not demo_path.exists():
            self.console.print(f"[red]Demo folder does not exist: {demo_path}[/red]")
            return

        self.console.print(f"[cyan]Launching Codex in {demo_path}...[/cyan]")

        try:
            if os.name == 'nt':
                proc = subprocess.Popen(
                    ["cmd", "/k", "codex"],
                    cwd=str(demo_path),
                    creationflags=subprocess.CREATE_NEW_CONSOLE
                )
            else:
                proc = subprocess.Popen(
                    ["codex"],
                    cwd=str(demo_path),
                    start_new_session=True
                )
            self._spawned_processes.append(proc)
            self.console.print("[green]Codex launched in new terminal.[/green]")
            self.console.print("[yellow]Remember: Press [D] to deploy when done editing![/yellow]")
        except Exception as e:
            self.console.print(f"[red]Failed to launch Codex: {e}[/red]")

    def _handle_sync_cloudflare(self):
        """Sync output folder to Cloudflare Pages."""
        from ..deploy.cloudflare import CloudflareDeployer, mark_deploy_complete

        if not self.config.cloudflare_project:
            self.console.print("[yellow]Cloudflare not configured. Go to main menu option [9].[/yellow]")
            return

        self.console.print("[cyan]Syncing to Cloudflare Pages...[/cyan]")

        deployer = CloudflareDeployer(
            project_name=self.config.cloudflare_project,
            output_dir=self.config.demos_dir
        )
        result = deployer.deploy()

        if result.success:
            mark_deploy_complete()  # Update timestamp so UI knows URLs are live
            self.console.print(f"[green]Synced successfully![/green]")
            self.console.print(f"[dim]URL: {result.url}[/dim]")
        else:
            self.console.print(f"[red]Sync failed: {result.message}[/red]")

    def _handle_push_to_discord(self):
        """Push current lead info to Discord."""
        if not self.discord_webhook_url:
            self.console.print("[yellow]Discord webhook not configured.[/yellow]")
            return

        lead = self.current_lead

        # Build embed
        embed = {
            "title": lead.business_name,
            "color": 0x00ff00,  # Green
            "fields": [
                {"name": "Phone", "value": lead.phone or "N/A", "inline": True},
                {"name": "City", "value": lead.city or "N/A", "inline": True},
            ]
        }

        if lead.demo_url:
            demo_url = self._transform_url(lead.demo_url)
            embed["fields"].append({"name": "Demo", "value": demo_url, "inline": False})

        if lead.stripe_payment_link:
            embed["fields"].append({"name": "Payment", "value": lead.stripe_payment_link, "inline": False})

        try:
            response = requests.post(
                self.discord_webhook_url,
                json={"embeds": [embed]},
                timeout=5
            )
            if response.status_code == 204:
                self.console.print("[green]Sent![/green]")
            else:
                self.console.print(f"[red]Error: {response.status_code}[/red]")
        except Exception as e:
            self.console.print(f"[red]Failed to send: {e}[/red]")

        Prompt.ask("[dim]Press Enter to continue[/dim]")

    def _handle_retire_variant(self):
        """Retire the current variant and rotate all leads to next variant.

        Uses the same rotation logic as selling, but:
        - Does NOT mark the lead as sold
        - Does NOT remove the lead from the sell list
        - Includes this lead in the rotation (generates new backup for it too)
        """
        if not self.current_lead.demo_id:
            self.console.print("[yellow]No demo available for this lead.[/yellow]")
            return

        # Get current primary demo to check variant
        primary_demo = self.demo_repo.get_primary_for_lead(self.current_lead.id)
        if not primary_demo:
            self.console.print("[yellow]No primary demo found.[/yellow]")
            return

        # Get the variant being used
        variant = self.variant_repo.get_by_id(primary_demo.template_variant_id)
        if not variant:
            self.console.print("[yellow]Variant not found.[/yellow]")
            return

        # Check if there's a backup to promote (required for rotation)
        backup_demo = self.demo_repo.get_backup_for_lead(self.current_lead.id)
        if not backup_demo:
            self.console.print("[red]No backup demo available! Cannot retire variant.[/red]")
            self.console.print("[dim]Wait for backup generation or try again later.[/dim]")
            return

        self.console.print(f"[yellow]Retiring {variant.variant_name}...[/yellow]")

        # Use the same rotation logic as selling, but include all leads
        if self.builder:
            try:
                self.console.print("[cyan]Processing variant rotation...[/cyan]")
                on_sale(
                    db=self.db,
                    business_type=self.business_type.name,
                    lead=self.current_lead,
                    builder=self.builder,
                    variant_repo=self.variant_repo,
                    demo_repo=self.demo_repo,
                    lead_repo=self.lead_repo,
                    include_all_leads=True,  # Include this lead in rotation (don't skip it)
                    customer_name="[RETIRED - Bad variant]"
                )
                self.console.print("[green]Variant rotation complete![/green]")

                # Refresh lead to get updated demo info
                self.current_lead = self.lead_repo.get_by_id(self.current_lead.id)

                # Check if we need more variants
                self._ensure_minimum_variants()
            except Exception as e:
                self.console.print(f"[red]Variant rotation failed: {e}[/red]")
        else:
            self.console.print("[red]Builder not available for rotation.[/red]")

    def _get_keypress(self) -> str:
        """Get a single keypress, handling arrow keys and escape on Windows."""
        try:
            import msvcrt
            key = msvcrt.getch()
            # Escape key
            if key == b'\x1b':
                return 'escape'
            # Enter key
            if key == b'\r':
                return 'enter'
            # Arrow keys on Windows send \xe0 or \x00 followed by the key code
            if key in (b'\xe0', b'\x00'):
                key2 = msvcrt.getch()
                if key2 == b'H':  # Up arrow
                    return 'up'
                elif key2 == b'P':  # Down arrow
                    return 'down'
                elif key2 == b'K':  # Left arrow
                    return 'left'
                elif key2 == b'M':  # Right arrow
                    return 'right'
                return ''
            return key.decode('utf-8', errors='ignore').lower()
        except ImportError:
            # Fallback for non-Windows
            return input().strip().lower()

    def _get_keypress_with_refresh(self) -> str:
        """Get keypress while polling for demo URL and payment status updates."""
        import time
        try:
            import msvcrt
            last_check = time.time()
            had_demo = bool(self.current_lead and self.current_lead.demo_url)
            # Track payment status for live updates
            old_subscription_status = self.current_lead.subscription_status if self.current_lead else None
            old_setup_fee_paid = self.current_lead.setup_fee_paid if self.current_lead else None

            while True:
                # Check if key is available
                if msvcrt.kbhit():
                    return self._get_keypress()

                # Every 2 seconds, check for updates
                if time.time() - last_check >= 2.0:
                    last_check = time.time()
                    if self.current_lead:
                        fresh = self.lead_repo.get_by_id(self.current_lead.id)
                        if fresh:
                            # Check if demo URL appeared
                            if not had_demo and fresh.demo_url:
                                self.current_lead = fresh
                                return '_refresh'
                            # Check if payment status changed
                            if (fresh.subscription_status != old_subscription_status or
                                fresh.setup_fee_paid != old_setup_fee_paid):
                                self.current_lead = fresh
                                return '_refresh'

                time.sleep(0.05)  # Small sleep to avoid busy-waiting
        except ImportError:
            return input().strip().lower()

    def _get_action_count(self) -> int:
        """Get the number of available actions based on current state."""
        if self.current_lead and self.current_lead.demo_url:
            return 9  # O, S, R, I, L, P, A, V, D
        elif self.current_position > 10:
            return 1  # M only
        return 0

    def _execute_selected_action(self):
        """Execute the currently selected action."""
        if not self.current_lead:
            return

        # If no demo yet, only M action available for queued positions
        if not self.current_lead.demo_url:
            if self.current_position > 10 and self.selected_action == 0:
                self._boost_lead_priority()
                self.console.print("[green]Lead moved to queue position 1.[/green]")
            return

        # Actions when demo exists: O, S, R, I, L, P, A, V, D (indices 0-8)
        actions = [
            self._handle_open_demo,
            self._handle_sold,
            self._handle_rejected,
            self._handle_ignored,
            self._handle_later,
            self._handle_push_to_discord,
            self._handle_edit_with_codex,
            self._handle_retire_variant,
            self._handle_sync_cloudflare,
        ]
        if 0 <= self.selected_action < len(actions):
            actions[self.selected_action]()

    def _handle_input(self) -> bool:
        """Handle user input. Returns False if user wants to exit."""
        self.console.print()
        self.console.print("[dim]←/→ browse leads, ↑/↓ select action, Enter confirm, Esc back[/dim] ", end="")

        # Poll for input while also checking for demo URL updates
        choice = self._get_keypress_with_refresh()
        if choice == '_refresh':
            return True  # Redisplay with updated demo URL
        self.console.print()  # New line after keypress

        # Lead navigation with left/right
        if choice == 'left':
            self._navigate(-1)
            return True
        elif choice == 'right':
            self._navigate(1)
            return True

        # Action selection with up/down
        action_count = self._get_action_count()
        if choice == 'up' and action_count > 0:
            self.selected_action = (self.selected_action - 1) % action_count
            return True
        elif choice == 'down' and action_count > 0:
            self.selected_action = (self.selected_action + 1) % action_count
            return True

        if choice == 'escape':
            return False

        if not self.current_lead:
            return choice != 'escape'

        # Letter keys select the action (don't execute)
        key_to_action = {'o': 0, 's': 1, 'r': 2, 'i': 3, 'l': 4, 'p': 5, 'a': 6, 'v': 7}
        if self.current_lead.demo_url and choice in key_to_action:
            self.selected_action = key_to_action[choice]
            return True
        elif not self.current_lead.demo_url and self.current_position > 10 and choice == 'm':
            self.selected_action = 0
            return True

        # Enter executes selected action
        if choice == 'enter':
            self._execute_selected_action()
            return True

        return True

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

    def run(self):
        """Run the sales mode loop."""
        self.running = True

        # Flush any leftover input from previous menus
        try:
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getch()
        except ImportError:
            pass  # Not on Windows

        # Load all pending leads for browsing
        self._load_pending_leads()
        self.current_lead = self._get_current_lead()

        try:
            while self.running:
                self.current_position = self.current_index + 1
                self._display()

                if not self._handle_input():
                    self.running = False
                    break

                if self.current_lead:
                    updated_lead = self.lead_repo.get_by_id(self.current_lead.id)
                    # Reload leads and advance if status changed from contactable (new/ignored)
                    if updated_lead and updated_lead.status not in (LeadStatus.NEW, LeadStatus.IGNORED):
                        self._load_pending_leads()
                        self.current_lead = self._get_current_lead()
        finally:
            self._cleanup_spawned_processes()

        self.console.print("\n[cyan]Exiting sales mode...[/cyan]")


class FollowUpMode:
    """Interactive mode for processing follow-up leads."""

    def __init__(
        self,
        db: DatabaseConnection,
        business_type: BusinessType,
        demo_service=None,
        hosting_service=None
    ):
        self.db = db
        self.business_type = business_type
        self.demo_service = demo_service
        self.hosting_service = hosting_service
        self.console = Console()

        self.lead_repo = LeadRepository(db, business_type.name)
        self.demo_repo = DemoRepository(db, business_type.name)
        self.variant_repo = TemplateVariantRepository(db, business_type.name)
        self.queue_repo = VariantGenerationQueueRepository(db)

        # Create enhanced StatusManager with variant lifecycle management
        self.status_manager = StatusManager(
            repository=self.lead_repo,
            variant_repo=self.variant_repo,
            demo_repo=self.demo_repo,
            queue_repo=self.queue_repo,
        )

        self.current_lead: Optional[Lead] = None
        self.current_index = 0
        self.follow_up_leads: list[Lead] = []
        self.total_follow_ups = 0
        self.running = True
        self.selected_action = 0  # Currently highlighted action
        self._spawned_processes: List[subprocess.Popen] = []

    def _load_follow_ups(self):
        """Load all follow-up leads."""
        self.follow_up_leads = self.lead_repo.get_all_follow_ups()
        counts = self.lead_repo.count_by_status()
        self.total_follow_ups = counts.get('follow_up', 0)
        if self.current_index >= len(self.follow_up_leads):
            self.current_index = max(0, len(self.follow_up_leads) - 1)

    def _get_current_lead(self) -> Optional[Lead]:
        """Get the lead at current index."""
        if self.follow_up_leads and 0 <= self.current_index < len(self.follow_up_leads):
            return self.follow_up_leads[self.current_index]
        return None

    def _navigate(self, direction: int):
        """Navigate through leads."""
        if not self.follow_up_leads:
            return
        new_index = self.current_index + direction
        if 0 <= new_index < len(self.follow_up_leads):
            self.current_index = new_index
            self.current_lead = self.follow_up_leads[self.current_index]

    def _create_follow_up_panel(self) -> Panel:
        """Create panel for follow-up lead display."""
        lead = self.current_lead
        table = Table(show_header=False, box=None, padding=(0, 2))
        table.add_column("Label", style="bold cyan", width=15)
        table.add_column("Value")

        table.add_row("Business:", lead.business_name)
        table.add_row("City:", lead.city)
        table.add_row("Phone:", lead.phone or "[dim]N/A[/dim]")
        table.add_row("Address:", lead.address or "[dim]N/A[/dim]")

        if lead.demo_url:
            table.add_row("Demo URL:", f"[link={lead.demo_url}]{lead.demo_url}[/link]")
        else:
            table.add_row("Demo URL:", "[dim]N/A[/dim]")

        # Show current variant being used
        current_variant = self.variant_repo.db.fetchone(f"""
            SELECT variant_name FROM template_variants_{self.business_type.name}
            WHERE queue_position = 1
        """)
        if current_variant:
            table.add_row("Using variant:", f"[yellow]{current_variant['variant_name']}[/yellow]")

        # Show available variants count
        available_variants = self.variant_repo.db.fetchone(f"""
            SELECT COUNT(*) as count FROM template_variants_{self.business_type.name}
            WHERE status = 'available'
        """)
        variant_count = available_variants['count'] if available_variants else 0

        # Check if variants are being generated
        generating_jobs = self.queue_repo.db.fetchone(f"""
            SELECT COUNT(*) as count FROM variant_generation_queue
            WHERE business_type = ? AND status IN ('pending', 'in_progress')
        """, (self.business_type.name,))
        is_generating = generating_jobs and generating_jobs['count'] > 0

        variant_display = f"{variant_count}/10"
        if is_generating:
            variant_display += " [cyan](Generating...)[/cyan]"
        table.add_row("Available variants:", variant_display)

        title = f"[Follow-Up] #{self.current_index + 1} of {self.total_follow_ups}"
        return Panel(table, title=title, box=box.ROUNDED, padding=(1, 2))

    def _create_shortcuts_panel(self) -> Panel:
        """Create shortcuts panel for follow-up mode with highlighting."""
        table = Table(show_header=False, box=None, padding=(0, 1))
        table.add_column("Key", width=5)
        table.add_column("Action", width=15)

        is_deployed = getattr(self, '_is_demo_deployed', True)
        shortcuts = [
            ("O", "Open Demo", "white", True),  # requires deployment
            ("S", "Sold", "green", False),
            ("R", "Rejected", "red", False),
            ("I", "Ignored", "grey62", False),
            ("A", "Agent CLI", "purple", False),
            ("D", "Deploy to webserver", "bright_blue", False),
        ]

        for i, (key, action, color, requires_deploy) in enumerate(shortcuts):
            if requires_deploy and not is_deployed:
                table.add_row(f"[dim]\\[{key}][/dim]", f"[dim]{action} (deploying...)[/dim]")
            elif i == self.selected_action:
                table.add_row(f"[black on bright_cyan]\\[{key}][/black on bright_cyan]", f"[black on bright_cyan]{action}[/black on bright_cyan]")
            else:
                table.add_row(f"[{color}]\\[{key}][/{color}]", f"[{color}]{action}[/{color}]")

        return Panel(table, title="Actions (↑/↓ select, Enter confirm)", box=box.ROUNDED, padding=(0, 1))

    def _display(self):
        """Display current follow-up lead."""
        clear_screen(self.console)

        # Refresh lead from database to get latest demo_url
        if self.current_lead:
            fresh_lead = self.lead_repo.get_by_id(self.current_lead.id)
            if fresh_lead:
                self.current_lead = fresh_lead

        if not self.current_lead:
            self.console.print(Panel(
                "[green]No follow-ups![/green]\n\n"
                "All follow-ups have been processed.\n"
                "Press Esc to go back.",
                title="Follow-Up Mode",
                box=box.ROUNDED
            ))
            return

        # Check if demo is deployed
        self._is_demo_deployed = True
        if self.current_lead.demo_id:
            demo_row = self.demo_repo.db.fetchone(f"""
                SELECT created_at FROM demos_{self.business_type.name}
                WHERE id = ?
            """, (self.current_lead.demo_id,))
            if demo_row:
                try:
                    from ..deploy.cloudflare import get_last_deploy_time
                    from datetime import datetime
                    created_str = demo_row['created_at'].replace('T', ' ')[:19]
                    demo_time = datetime.strptime(created_str, "%Y-%m-%d %H:%M:%S").timestamp()
                    last_deploy = get_last_deploy_time()
                    self._is_demo_deployed = demo_time <= last_deploy
                except (ValueError, ImportError):
                    pass

        self.console.print(self._create_follow_up_panel())
        self.console.print()
        self.console.print(self._create_shortcuts_panel())

    def _get_keypress(self) -> str:
        """Get a single keypress."""
        try:
            import msvcrt
            key = msvcrt.getch()
            if key == b'\x1b':
                return 'escape'
            if key == b'\r':
                return 'enter'
            if key in (b'\xe0', b'\x00'):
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

    def _handle_open_demo(self):
        """Open demo URL in browser."""
        if not getattr(self, '_is_demo_deployed', True):
            self.console.print("[yellow]Demo is still deploying... please wait.[/yellow]")
            return
        if self.current_lead.demo_url:
            self.console.print(f"[cyan]Opening {self.current_lead.demo_url}[/cyan]")
            if self.hosting_service:
                self.hosting_service.open_demo(self.current_lead.demo_url)
            else:
                webbrowser.open(self.current_lead.demo_url)
        else:
            self.console.print("[yellow]No demo URL available for this lead.[/yellow]")

    def _handle_edit_with_codex(self):
        """Spawn Codex CLI in the demo's directory."""
        if not self.current_lead.demo_id:
            self.console.print("[yellow]No demo available for this lead.[/yellow]")
            return

        demo = self.demo_repo.get_by_id(self.current_lead.demo_id)
        if not demo or not demo.output_folder:
            self.console.print("[yellow]Demo folder not found.[/yellow]")
            return

        demo_path = Path(demo.output_folder)
        if not demo_path.exists():
            self.console.print(f"[red]Demo folder does not exist: {demo_path}[/red]")
            return

        self.console.print(f"[cyan]Launching Codex in {demo_path}...[/cyan]")

        try:
            if os.name == 'nt':
                proc = subprocess.Popen(
                    ["cmd", "/k", "codex"],
                    cwd=str(demo_path),
                    creationflags=subprocess.CREATE_NEW_CONSOLE
                )
            else:
                proc = subprocess.Popen(
                    ["codex"],
                    cwd=str(demo_path),
                    start_new_session=True
                )
            self._spawned_processes.append(proc)
            self.console.print("[green]Codex launched in new terminal.[/green]")
            self.console.print("[yellow]Remember: Press [D] to deploy when done editing![/yellow]")
        except Exception as e:
            self.console.print(f"[red]Failed to launch Codex: {e}[/red]")

    def _handle_sync_cloudflare(self):
        """Sync output folder to Cloudflare Pages."""
        from ..deploy.cloudflare import CloudflareDeployer, mark_deploy_complete

        if not self.config.cloudflare_project:
            self.console.print("[yellow]Cloudflare not configured. Go to main menu option [9].[/yellow]")
            return

        self.console.print("[cyan]Syncing to Cloudflare Pages...[/cyan]")

        deployer = CloudflareDeployer(
            project_name=self.config.cloudflare_project,
            output_dir=self.config.demos_dir
        )
        result = deployer.deploy()

        if result.success:
            mark_deploy_complete()  # Update timestamp so UI knows URLs are live
            self.console.print(f"[green]Synced successfully![/green]")
            self.console.print(f"[dim]URL: {result.url}[/dim]")
        else:
            self.console.print(f"[red]Sync failed: {result.message}[/red]")

    def _handle_sold(self):
        """Mark lead as sold."""
        notes = Prompt.ask("Notes (optional)", default="")
        if self.status_manager.mark_sold(self.current_lead.id, notes or None):
            self.console.print("[green]Marked as SOLD![/green]")

    def _handle_rejected(self):
        """Mark lead as rejected."""
        notes = Prompt.ask("Notes (optional)", default="")
        if self.status_manager.mark_rejected(self.current_lead.id, notes or None):
            self.console.print("[red]Marked as REJECTED.[/red]")

    def _handle_ignored(self):
        """Mark lead as ignored."""
        notes = Prompt.ask("Notes (optional)", default="")
        self.lead_repo.mark_ignored(self.current_lead.id, notes or None)
        self.console.print("[grey62]Marked as IGNORED.[/grey62]")

    def _execute_selected_action(self):
        """Execute the currently selected action."""
        if not self.current_lead:
            return

        # Actions: O, S, R, I, A, D (indices 0-5)
        actions = [
            self._handle_open_demo,
            self._handle_sold,
            self._handle_rejected,
            self._handle_ignored,
            self._handle_edit_with_codex,
            self._handle_sync_cloudflare,
        ]
        if 0 <= self.selected_action < len(actions):
            actions[self.selected_action]()

    def _handle_input(self) -> bool:
        """Handle user input."""
        self.console.print()
        self.console.print("[dim]←/→ browse leads, ↑/↓ select action, Enter confirm, Esc back[/dim] ", end="")

        choice = self._get_keypress()
        self.console.print()

        # Lead navigation with left/right
        if choice == 'left':
            self._navigate(-1)
            return True
        elif choice == 'right':
            self._navigate(1)
            return True

        # Action selection with up/down
        action_count = 5  # O, S, R, I, A
        if choice == 'up':
            self.selected_action = (self.selected_action - 1) % action_count
            return True
        elif choice == 'down':
            self.selected_action = (self.selected_action + 1) % action_count
            return True

        if choice == 'escape':
            return False

        if not self.current_lead:
            return choice != 'escape'

        # Letter keys select the action (don't execute)
        key_to_action = {'o': 0, 's': 1, 'r': 2, 'i': 3, 'a': 4}
        if choice in key_to_action:
            self.selected_action = key_to_action[choice]
            return True

        # Enter executes selected action
        if choice == 'enter':
            self._execute_selected_action()
            return True

        return True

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

    def run(self):
        """Run the follow-up mode loop."""
        self.running = True

        try:
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getch()
        except ImportError:
            pass

        self._load_follow_ups()
        self.current_lead = self._get_current_lead()

        try:
            while self.running:
                self._display()

                if not self._handle_input():
                    self.running = False
                    break

                if self.current_lead:
                    updated_lead = self.lead_repo.get_by_id(self.current_lead.id)
                    if updated_lead and updated_lead.status != LeadStatus.FOLLOW_UP:
                        self._load_follow_ups()
                        self.current_lead = self._get_current_lead()
        finally:
            self._cleanup_spawned_processes()

        self.console.print("\n[cyan]Exiting follow-up mode...[/cyan]")
