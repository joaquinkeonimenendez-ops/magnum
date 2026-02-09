"""Sales mode interface for Magnum."""

import subprocess
import os
import requests
import time
from typing import Optional, List
from pathlib import Path

from rich.console import Console
from rich.prompt import Prompt, Confirm
from rich.panel import Panel
from rich.table import Table
from rich import box

from ..database.connection import DatabaseConnection
from ..database.repository import (
    LeadRepository,
    DemoRepository,
    TemplateVariantRepository,
    VariantGenerationQueueRepository,
    EnrichedDataRepository,
    PhotoRepository,
)
from ..database.models import Lead, LeadStatus, BusinessType
from ..leads.status import StatusManager
from .components import create_lead_panel, create_shortcuts_panel, clear_screen
from ..variants.rotation import on_sale
from ..utils import open_in_browser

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

        # Get sort preference from config
        sort_ascending = config.get(f'sort_ascending_{business_type.name}', False) if config else False
        self.lead_repo = LeadRepository(db, business_type.name, sort_ascending=sort_ascending)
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

        # Cache for agent count to avoid subprocess calls on every display
        self._cached_agent_count = 0
        self._agent_count_last_updated = 0.0
        self._agent_count_cache_ttl = 2.0  # Refresh every 2 seconds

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

        # Buffer worker didn't finish - continue without demo, user can press [2] later
        self.console.print("[dim]Demo still generating. Press [2] to open live demo when ready.[/dim]")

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

        # Check enriched data for website anomaly (used for bottom warning)
        enriched_repo = EnrichedDataRepository(self.db, self.business_type.name)
        enriched = enriched_repo.get_by_lead(self.current_lead.id)

        # Get available variants count (all non-retired variants)
        available_variants = self.variant_repo.db.fetchone(f"""
            SELECT COUNT(*) as count FROM template_variants_{self.business_type.name}
            WHERE status != 'retired'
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

        # Look up sync status for this lead's demo
        is_synced = None
        if self.current_lead.demo_id:
            demo = self.demo_repo.get_by_id(self.current_lead.demo_id)
            if demo:
                is_synced = demo.synced_at is not None

        lead_panel = create_lead_panel(
            self.current_lead,
            self.current_position,
            self.total_pending,
            self.business_type.display_name,
            available_variants=variant_count,
            current_variant_name=current_variant_name,
            is_generating=is_generating,
            demo_url_override=self._transform_url(self.current_lead.demo_url),
            is_synced=is_synced
        )

        has_demo = bool(self.current_lead.demo_url)
        # Count leads with failed enrichment (have demo but not enriched, with google maps url)
        failed_enrichment_count = self._count_failed_enrichments()
        shortcuts_panel = create_shortcuts_panel(has_demo=has_demo, position=self.current_position, selected=self.selected_action, failed_enrichment_count=failed_enrichment_count)

        self.console.print(lead_panel)
        self.console.print()
        self.console.print(shortcuts_panel)

        # Show running Claude/Codex processes count
        running_count = self._count_running_agents()
        self.console.print()
        if running_count > 3:
            color = "red"
        elif running_count == 3:
            color = "yellow"
        elif running_count >= 1:
            color = "white"
        else:
            color = "dim"
        self.console.print(f"[{color}]Active agentic processes: {running_count}[/{color}]")

        # Show anomaly warning at bottom if lead already has a website
        if enriched and enriched.website:
            self.console.print()
            self.console.print(Panel(
                f"[bold white on red] ANOMALY DETECTED [/bold white on red]\n\n"
                f"[bold yellow]Lead already has a website:[/bold yellow]\n"
                f"[cyan]{enriched.website}[/cyan]",
                title="[bold red]WARNING[/bold red]",
                box=box.HEAVY,
                border_style="red",
                padding=(1, 2)
            ))

        # Show web results found by Haiku for human verification
        if enriched and enriched.qualification_web_results:
            web_results_text = "[dim]Web search results found during qualification:[/dim]\n\n"
            for i, wr in enumerate(enriched.qualification_web_results[:3], 1):
                title = wr.get('title', 'Unknown')[:50]
                url = wr.get('url', '')
                web_results_text += f"  {i}. [bold]{title}[/bold]\n     [cyan]{url}[/cyan]\n"
            self.console.print()
            self.console.print(Panel(
                web_results_text.strip(),
                title="[bold blue]Qualification Web Results[/bold blue]",
                box=box.ROUNDED,
                border_style="blue",
                padding=(0, 1)
            ))

    def _handle_sold(self):
        """Handle marking lead as sold."""
        if not Confirm.ask("Are you sure you want to mark lead as SOLD?", default=False):
            self.console.print("[dim]Cancelled.[/dim]")
            return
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

        # Count all non-retired variants (available + in_use)
        total = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM template_variants_{self.business_type.name}
            WHERE status != 'retired'
        """)
        total_count = total['count'] if total else 0

        # Early exit if we already have enough variants
        if total_count >= min_count:
            return

        available_count = total_count  # For display purposes

        # Count pending/in_progress jobs already in queue for THIS business type
        pending_count = queue_repo.get_pending_count(self.business_type.name)
        in_progress_count = queue_repo.get_in_progress_count_for_type(self.business_type.name)

        # Get queued variant names
        queued_variants = self.db.fetchall("""
            SELECT variant_name FROM variant_generation_queue
            WHERE business_type = ? AND status NOT IN ('failed', 'cancelled')
        """, (self.business_type.name,))
        queued_variant_names = {row['variant_name'] for row in queued_variants}

        # Get DB variant names
        all_variants = self.db.fetchall(f"""
            SELECT variant_name FROM template_variants_{self.business_type.name}
        """)
        db_variant_names = {row['variant_name'] for row in all_variants}

        # Count incomplete variants on disk (not in DB, not queued)
        # These will be detected and queued for regeneration later
        templates_dir = self.config.templates_dir / self.business_type.name
        incomplete_not_in_db = 0
        if templates_dir.exists():
            for item in templates_dir.iterdir():
                if item.is_dir() and item.name.startswith("variant_") and not item.name.endswith("_retired"):
                    if item.name not in db_variant_names and item.name not in queued_variant_names:
                        has_completed = (item / "completed.txt").exists()
                        if not has_completed:
                            incomplete_not_in_db += 1

        # Total expected = existing + pending + in_progress + incomplete (will be regenerated)
        total_expected = total_count + pending_count + in_progress_count + incomplete_not_in_db

        if total_expected < min_count:
            needed = min_count - total_expected
            self.console.print(f"[yellow]Only {available_count}/10 variants available ({pending_count + in_progress_count} in queue). Queuing {needed} new variant(s)...[/yellow]")

            # Extract numbers and find max
            max_num = 0
            for v in list(all_variants) + list(queued_variants):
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
        if not Confirm.ask("Are you sure you want to mark lead as REJECTED?", default=False):
            self.console.print("[dim]Cancelled.[/dim]")
            return
        notes = Prompt.ask("Notes (optional)", default="")
        if self.status_manager.mark_rejected(self.current_lead.id, notes or None):
            self.console.print("[red]Marked as REJECTED.[/red]")
        else:
            self.console.print("[red]Failed to update status.[/red]")

    def _handle_later(self):
        """Handle moving to follow-up list."""
        if not Confirm.ask("Are you sure you want to mark lead as FOLLOW-UP?", default=False):
            self.console.print("[dim]Cancelled.[/dim]")
            return
        notes = Prompt.ask("Notes (optional)", default="")

        if self.status_manager.mark_follow_up(self.current_lead.id, notes or None):
            self.console.print("[blue]Moved to follow-up list.[/blue]")

            # Retire variant and rotate backups (same behavior as sold)
            if self.builder and self.current_lead.demo_id:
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
                        preserve_statuses=("sold", "follow_up")
                    )
                    self.console.print("[green]Variant rotation complete![/green]")

                    # Ensure we keep enough variants available
                    self._ensure_minimum_variants()
                except Exception as e:
                    self.console.print(f"[red]Variant rotation failed: {e}[/red]")
        else:
            self.console.print("[red]Failed to update status.[/red]")

    def _handle_ignored(self):
        """Handle marking as ignored, with auto-reject after threshold."""
        # Check if this will trigger auto-reject
        current_count = self.current_lead.ignore_count
        will_auto_reject = (current_count + 1) >= self.auto_reject_ignore_count

        if will_auto_reject:
            self.console.print(f"[red]This will AUTO-REJECT (ignored {current_count + 1} times)[/red]")
            if not Confirm.ask("Are you sure you want to mark lead as IGNORED and AUTO-REJECT?", default=False):
                self.console.print("[dim]Cancelled.[/dim]")
                return
            notes = Prompt.ask("Notes (optional)", default="")
            reject_notes = f"Auto rejected - {notes}" if notes else "Auto rejected"
            self.lead_repo.mark_ignored(self.current_lead.id, notes or None)
            self.lead_repo.auto_reject(self.current_lead.id, reject_notes)
            self.console.print(f"[red]Auto-REJECTED.[/red]")
        else:
            if not Confirm.ask("Are you sure you want to mark lead as IGNORED?", default=False):
                self.console.print("[dim]Cancelled.[/dim]")
                return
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
        if self.current_lead.demo_url:
            url = self._transform_url(self.current_lead.demo_url)
            # Normalize legacy localhost URLs that included /output
            if url and "localhost" in url and "/output/" in url:
                url = url.replace("/output/", "/", 1)
            self.console.print(f"[cyan]Opening {url}[/cyan]")
            open_in_browser(url)
        else:
            self.console.print("[yellow]No demo URL available for this lead.[/yellow]")

    def _handle_open_local_demo(self):
        """Open local (localhost) demo URL in browser."""
        if not self.current_lead or not self.current_lead.demo_id:
            self.console.print("[yellow]No demo available for this lead.[/yellow]")
            return

        demo = self.demo_repo.get_by_id(self.current_lead.demo_id)
        if demo and demo.slug and self.hosting_service:
            if self.hosting_service.ensure_running():
                base_slug = demo.slug.replace('-backup', '')
                url = self.hosting_service.get_demo_url(base_slug)
                self.console.print(f"[cyan]Opening {url}[/cyan]")
                self.hosting_service.open_demo(url)
                return
            self.console.print("[yellow]Local demo server is not running.[/yellow]")

        if demo and demo.output_folder:
            demo_index = Path(demo.output_folder) / "index.html"
            if demo_index.exists():
                self.console.print(f"[cyan]Opening {demo_index}[/cyan]")
                open_in_browser(demo_index.as_uri())
                return

        if demo and demo.local_url:
            self.console.print(f"[cyan]Opening {demo.local_url}[/cyan]")
            open_in_browser(demo.local_url)
            return

        if demo and demo.slug and self.config:
            base_slug = demo.slug.replace('-backup', '')
            url = f"{self.config.demo_base_url.rstrip('/')}/{base_slug}/"
            self.console.print(f"[cyan]Opening {url}[/cyan]")
            open_in_browser(url)
            return

    def _handle_view_google_maps(self):
        """Open Google Maps listing in browser."""
        if self.current_lead.google_maps_url:
            import re
            url = self.current_lead.google_maps_url
            # Force English language by replacing hl= parameter
            if 'hl=' in url:
                url = re.sub(r'hl=[a-z]{2}(-[A-Z]{2})?', 'hl=en', url)
            elif '?' in url:
                url += '&hl=en'
            else:
                url += '?hl=en'
            self.console.print(f"[cyan]Opening Google Maps listing[/cyan]")
            open_in_browser(url)
        else:
            self.console.print("[yellow]No Google Maps URL available for this lead.[/yellow]")

    def _handle_call_with_quo(self):
        """Start a call via Quo (OpenPhone) deep link."""
        if not self.current_lead.phone:
            self.console.print("[yellow]No phone number available for this lead.[/yellow]")
            return

        # Strip to digits only for the deep link
        digits = ''.join(c for c in self.current_lead.phone if c.isdigit())
        if not digits:
            self.console.print("[yellow]Invalid phone number.[/yellow]")
            return

        url = f"openphone://dial?number={digits}&action=call"
        self.console.print(f"[cyan]Calling {self.current_lead.phone} via Quo...[/cyan]")
        try:
            os.startfile(url)
        except Exception as e:
            self.console.print(f"[red]Failed to open Quo: {e}[/red]")
            self.console.print("[dim]Make sure Quo (OpenPhone) is installed.[/dim]")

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

        self.demo_repo.mark_unsynced(self.current_lead.demo_id)
        self.console.print(f"[cyan]Launching Codex in {demo_path}...[/cyan]")

        try:
            if os.name == 'nt':
                proc = subprocess.Popen(
                    ["cmd", "/k", "codex", "--yolo", "--search"],
                    cwd=str(demo_path),
                    creationflags=subprocess.CREATE_NEW_CONSOLE
                )
            else:
                proc = subprocess.Popen(
                    ["codex", "--yolo", "--search"],
                    cwd=str(demo_path),
                    start_new_session=True
                )
            self._spawned_processes.append(proc)
            self.console.print("[green]Codex launched in new terminal.[/green]")
            self.console.print("[yellow]Remember: Press [14] to deploy when done editing![/yellow]")
        except Exception as e:
            self.console.print(f"[red]Failed to launch Codex: {e}[/red]")

    def _handle_edit_with_claude(self):
        """Spawn Claude CLI in the demo's directory."""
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

        self.demo_repo.mark_unsynced(self.current_lead.demo_id)
        self.console.print(f"[cyan]Launching Claude in {demo_path}...[/cyan]")

        try:
            if os.name == 'nt':
                proc = subprocess.Popen(
                    ["cmd", "/k", "claude", "--dangerously-skip-permissions"],
                    cwd=str(demo_path),
                    creationflags=subprocess.CREATE_NEW_CONSOLE
                )
            else:
                proc = subprocess.Popen(
                    ["claude", "--dangerously-skip-permissions"],
                    cwd=str(demo_path),
                    start_new_session=True
                )
            self._spawned_processes.append(proc)
            self.console.print("[green]Claude launched in new terminal.[/green]")
            self.console.print("[yellow]Remember: Press [14] to deploy when done editing![/yellow]")
        except Exception as e:
            self.console.print(f"[red]Failed to launch Claude: {e}[/red]")

    def _handle_edit_variants(self):
        """Open the variant editor menu from sales mode."""
        if not self.config:
            self.console.print("[yellow]Config not available. Use main menu to edit variants.[/yellow]")
            return

        try:
            from .main_menu import MainMenu
        except Exception as exc:
            self.console.print(f"[red]Failed to open variant editor: {exc}[/red]")
            return

        if self.current_lead and self.current_lead.demo_id:
            self.demo_repo.mark_unsynced(self.current_lead.demo_id)

        menu = MainMenu(self.config, self.db)
        menu._current_business_type = self.business_type
        menu._edit_current_variant_menu()

    def _handle_sync_cloudflare(self):
        """Sync output folder to Cloudflare Pages."""
        from ..deploy.cloudflare import CloudflareDeployer

        if not self.config.cloudflare_project:
            self.console.print("[yellow]Cloudflare not configured. Go to main menu option [9].[/yellow]")
            return

        self.console.print("[cyan]Syncing to Cloudflare Pages...[/cyan]")

        deployer = CloudflareDeployer(
            project_name=self.config.cloudflare_project,
            output_dir=self.config.demos_dir,
            public_url=self.config.public_base_url
        )
        result = deployer.deploy()

        if result.success:
            self.demo_repo.mark_all_synced()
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
        demo_url = self._transform_url(lead.demo_url) if lead.demo_url else "N/A"
        business_name = lead.business_name

        # Build embed
        embed = {
            "title": business_name,
            "color": 0x00ff00,  # Green
            "fields": [
                {"name": "Phone", "value": lead.phone or "N/A", "inline": True},
                {"name": "City", "value": lead.city or "N/A", "inline": True},
            ]
        }

        if lead.demo_url:
            embed["fields"].append({"name": "Demo", "value": demo_url, "inline": False})

        if lead.stripe_payment_link or lead.stripe_payment_link_discount:
            if lead.stripe_payment_link:
                embed["fields"].append({"name": "Payment (Standard)", "value": lead.stripe_payment_link, "inline": False})
            if lead.stripe_payment_link_discount:
                embed["fields"].append({"name": "Payment (Discount)", "value": lead.stripe_payment_link_discount, "inline": False})

        # Add message templates
        text_spoke = f"Hey— Josh here.\nHere's the website link we just talked about:\n{demo_url}\nLet me know what you think — I can make adjustments if needed."

        text_cold = f"Hi, this is Josh.\nI came across {business_name} on Google and noticed there wasn't a website linked, so I put together a demo site to show what one could look like for the business.\n\nHere's the link if you'd like to take a look:\n{demo_url}\n\nIf you have any feedback, I can make adjustments.\n\nIf you'd prefer not to receive texts, just reply STOP."

        email_spoke = f"Subject: Website we just discussed\n\nHi,\n\nGreat speaking with you just now.\nHere's the link to the website we discussed for {business_name}:\n{demo_url}\n\nLet me know what you think — I can make adjustments if needed.\n\nBest,\nJosh"

        email_cold = f"Subject: Website demo for {business_name}\n\nHello,\n\nI came across {business_name} on Google and didn't see a website linked on the listing, so I put together a demo site to show what one could look like for your business.\n\nHere's the link:\n{demo_url}\n\nIf you have any feedback, I can make adjustments.\n\nBest,\nJosh"

        embed["fields"].append({"name": "📱 Text (spoke to owner)", "value": f"```{text_spoke}```", "inline": False})
        embed["fields"].append({"name": "📱 Text (cold)", "value": f"```{text_cold}```", "inline": False})
        embed["fields"].append({"name": "📧 Email (spoke to owner)", "value": f"```{email_spoke}```", "inline": False})
        embed["fields"].append({"name": "📧 Email (cold)", "value": f"```{email_cold}```", "inline": False})
        embed["fields"].append({"name": "📞 Call Script", "value": "https://docs.google.com/document/d/1VFbpSF5FsJJSJ0gPFw5GutZNDwvzc5rGdNT24nKPiAE/edit?usp=sharing", "inline": False})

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

    def _handle_edit_owner_email(self):
        """Edit the owner.txt file for this demo's contact form."""
        if not self.current_lead.demo_id:
            self.console.print("[yellow]No demo available for this lead.[/yellow]")
            return

        demo = self.demo_repo.get_by_id(self.current_lead.demo_id)
        if not demo or not demo.output_folder:
            self.console.print("[yellow]Demo folder not found.[/yellow]")
            return

        demo_path = Path(demo.output_folder)
        owner_file = demo_path / "owner.txt"

        # Show current email if exists
        current_email = ""
        if owner_file.exists():
            current_email = owner_file.read_text().strip()
            self.console.print(f"[dim]Current email: {current_email}[/dim]")

        # Prompt for new email
        new_email = Prompt.ask("Enter owner email", default=current_email)

        if new_email.strip():
            if new_email.strip() != current_email:
                owner_file.write_text(new_email.strip())
                self.demo_repo.mark_unsynced(self.current_lead.demo_id)
                self.console.print(f"[green]Updated owner.txt to: {new_email.strip()}[/green]")
            else:
                self.console.print("[dim]No changes made.[/dim]")
        else:
            self.console.print("[yellow]No email entered, keeping existing value.[/yellow]")

    def _count_running_agents(self) -> int:
        """Count all running Claude/Codex processes system-wide (cached)."""
        # Return cached value if still fresh
        now = time.time()
        if now - self._agent_count_last_updated < self._agent_count_cache_ttl:
            return self._cached_agent_count

        # Cache expired, refresh count
        try:
            if os.name == 'nt':
                # Windows: use tasklist
                result = subprocess.run(
                    ['tasklist', '/FI', 'IMAGENAME eq claude.exe', '/FO', 'CSV', '/NH'],
                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=2
                )
                claude_count = len([line for line in result.stdout.strip().split('\n') if line and 'claude' in line.lower()])

                result = subprocess.run(
                    ['tasklist', '/FI', 'IMAGENAME eq codex.exe', '/FO', 'CSV', '/NH'],
                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=2
                )
                codex_count = len([line for line in result.stdout.strip().split('\n') if line and 'codex' in line.lower()])

                self._cached_agent_count = claude_count + codex_count
            else:
                # Unix: use pgrep
                claude_count = 0
                codex_count = 0
                try:
                    result = subprocess.run(['pgrep', '-c', 'claude'], capture_output=True, text=True, timeout=2)
                    claude_count = int(result.stdout.strip()) if result.returncode == 0 else 0
                except:
                    pass
                try:
                    result = subprocess.run(['pgrep', '-c', 'codex'], capture_output=True, text=True, timeout=2)
                    codex_count = int(result.stdout.strip()) if result.returncode == 0 else 0
                except:
                    pass
                self._cached_agent_count = claude_count + codex_count
        except:
            # Fallback to tracking spawned processes only
            count = 0
            for proc in self._spawned_processes:
                if proc.poll() is None:
                    count += 1
            self._cached_agent_count = count

        self._agent_count_last_updated = now
        return self._cached_agent_count

    def _count_failed_enrichments(self) -> int:
        """Count leads with failed enrichment (have demo but not enriched)."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM leads_{self.business_type.name}
            WHERE demo_url IS NOT NULL
            AND is_enriched = 0
            AND google_maps_url IS NOT NULL
            AND status IN ('new', 'ignored', 'follow_up')
        """)
        return result['count'] if result else 0

    def _handle_retry_all_enrichments(self):
        """Retry enrichment for all leads with failed enrichment and rebuild their demos."""
        from ..enrichment.scraper import scrape_lead_sync
        from ..database.models import Photo, EnrichedData

        # Get all leads with failed enrichment
        failed_leads = self.db.fetchall(f"""
            SELECT * FROM leads_{self.business_type.name}
            WHERE demo_url IS NOT NULL
            AND is_enriched = 0
            AND google_maps_url IS NOT NULL
            AND status IN ('new', 'ignored', 'follow_up')
        """)

        if not failed_leads:
            self.console.print("[yellow]No failed enrichments to retry.[/yellow]")
            return

        if not self.builder:
            self.console.print("[red]Builder not available - cannot rebuild demos.[/red]")
            return

        self.console.print(f"[cyan]Retrying enrichment for {len(failed_leads)} lead(s)...[/cyan]")

        photo_repo = PhotoRepository(self.db, self.business_type.name)
        enriched_repo = EnrichedDataRepository(self.db, self.business_type.name)

        # Get photos directory from config
        photos_dir = self.config.photos_dir if self.config else None
        if not photos_dir:
            self.console.print("[red]Photos directory not configured.[/red]")
            return

        success_count = 0
        fail_count = 0

        for row in failed_leads:
            lead_id = row['id']
            business_name = row['business_name']
            maps_url = row['google_maps_url']
            demo_id = row['demo_id']

            self.console.print(f"[dim]Scraping {business_name}...[/dim]", end=" ")

            try:
                result = scrape_lead_sync(
                    maps_url=maps_url,
                    lead_id=lead_id,
                    photos_dir=photos_dir,
                    business_type=self.business_type.name
                )

                if not result.success:
                    self.console.print(f"[red]Failed: {result.error}[/red]")
                    fail_count += 1
                    continue

                # Save enriched data
                reviews_data = [
                    {'name': r.name, 'rating': r.rating, 'text': r.text}
                    for r in result.reviews
                ] if result.reviews else []

                enriched = EnrichedData(
                    lead_id=lead_id,
                    hours_json=result.hours,
                    is_24_7=result.is_24_7,
                    website=result.website,
                    description=result.description,
                    categories=result.categories,
                    photo_count=len(result.photo_urls),
                    reviews=reviews_data
                )
                enriched_repo.create_or_update(enriched)

                # Save photo records
                for i, local_path in enumerate(result.photo_urls):
                    if Path(local_path).exists():
                        photo = Photo(
                            lead_id=lead_id,
                            photo_url='',
                            local_path=local_path,
                            photo_type='general',
                            is_primary=(i == 0)
                        )
                        photo_repo.create(photo)

                # Mark lead as enriched
                self.lead_repo.mark_enriched(lead_id)
                self.console.print("[green]OK[/green]", end=" ")

                # Rebuild demo with enriched data
                if demo_id:
                    self.console.print("[dim]Rebuilding demos...[/dim]", end=" ")
                    try:
                        # Get the lead, demo, and variant
                        lead = self.lead_repo.get_by_id(lead_id)
                        demo = self.demo_repo.get_by_id(demo_id)
                        if demo and lead:
                            variant = self.variant_repo.get_by_id(demo.template_variant_id)
                            photos = photo_repo.get_by_lead(lead_id)
                            demo_path = Path(demo.output_folder)

                            if variant:
                                # Render and overwrite primary (index.html)
                                html_content = self.builder.renderer.render_template(variant, lead, photos, enriched)
                                with open(demo_path / "index.html", 'w', encoding='utf-8') as f:
                                    f.write(html_content)

                                # Also rebuild backup if it exists
                                backup_file = demo_path / "backup.html"
                                if backup_file.exists():
                                    backup_demo = self.demo_repo.get_backup_for_lead(lead_id)
                                    if backup_demo:
                                        backup_variant = self.variant_repo.get_by_id(backup_demo.template_variant_id)
                                        if backup_variant:
                                            backup_html = self.builder.renderer.render_template(backup_variant, lead, photos, enriched)
                                            with open(backup_file, 'w', encoding='utf-8') as f:
                                                f.write(backup_html)

                                # Copy new photos
                                if photos:
                                    self.builder._copy_photos(photos, demo_path)
                                self.console.print("[green]Rebuilt[/green]")
                            else:
                                self.console.print("[yellow]Variant not found[/yellow]")
                        else:
                            self.console.print("[yellow]Demo/Lead not found[/yellow]")
                    except Exception as e:
                        self.console.print(f"[red]Rebuild failed: {e}[/red]")
                else:
                    self.console.print()

                success_count += 1

            except Exception as e:
                self.console.print(f"[red]Error: {e}[/red]")
                fail_count += 1

        self.console.print()
        self.console.print(f"[green]Enrichment complete: {success_count} succeeded, {fail_count} failed[/green]")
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

        self.demo_repo.mark_all_unsynced()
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
            # Combine fast two-digit numbers (e.g., 10-15)
            if key.isdigit():
                if key == b'1':
                    start_time = time.time()
                    while time.time() - start_time < 0.35:
                        if msvcrt.kbhit():
                            key2 = msvcrt.getch()
                            if key2 in (b'0', b'1', b'2', b'3', b'4', b'5'):
                                return (key + key2).decode('utf-8', errors='ignore')
                            if key2.isdigit():
                                return (key + key2).decode('utf-8', errors='ignore')
                            return key.decode('utf-8', errors='ignore')
                        time.sleep(0.01)
                return key.decode('utf-8', errors='ignore')
            return key.decode('utf-8', errors='ignore').lower()
        except ImportError:
            # Fallback for non-Windows
            return input().strip().lower()

    def _get_keypress_with_refresh(self) -> str:
        """Get keypress while polling for demo URL, payment status, enriched data, and agent count updates."""
        import time
        try:
            import msvcrt
            last_check = time.time()
            had_demo = bool(self.current_lead and self.current_lead.demo_url)
            # Track status for auto-ignore detection
            old_status = self.current_lead.status if self.current_lead else None
            # Track payment status for live updates
            old_subscription_status = self.current_lead.subscription_status if self.current_lead else None
            old_setup_fee_paid = self.current_lead.setup_fee_paid if self.current_lead else None
            # Track enriched data website for anomaly detection
            enriched_repo = EnrichedDataRepository(self.db, self.business_type.name)
            old_enriched = enriched_repo.get_by_lead(self.current_lead.id) if self.current_lead else None
            had_website = bool(old_enriched and old_enriched.website)
            # Track agent count for periodic refresh
            old_agent_count = self._cached_agent_count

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
                            # Check if status changed (e.g., auto-ignored)
                            if fresh.status != old_status:
                                # Reload the pending leads list so ignored lead moves to back
                                self._load_pending_leads()
                                self.current_lead = self._get_current_lead()
                                return '_refresh'
                            # Check if demo URL appeared
                            if not had_demo and fresh.demo_url:
                                self.current_lead = fresh
                                return '_refresh'
                            # Check if payment status changed
                            if (fresh.subscription_status != old_subscription_status or
                                fresh.setup_fee_paid != old_setup_fee_paid):
                                self.current_lead = fresh
                                return '_refresh'
                        # Check if enriched data website appeared (anomaly detection)
                        new_enriched = enriched_repo.get_by_lead(self.current_lead.id)
                        if not had_website and new_enriched and new_enriched.website:
                            return '_refresh'
                    # Check if agent count changed (force cache refresh)
                    new_agent_count = self._count_running_agents()
                    if new_agent_count != old_agent_count:
                        old_agent_count = new_agent_count
                        return '_refresh'

                time.sleep(0.05)  # Small sleep to avoid busy-waiting
        except ImportError:
            return input().strip().lower()

    def _get_action_count(self) -> int:
        """Get the number of available actions based on current state."""
        if self.current_lead and self.current_lead.demo_url:
            base_count = 15  # 1-15 actions when demo exists
            # Add retry enrichment option if there are failed enrichments
            if self._count_failed_enrichments() > 0:
                base_count += 1
            return base_count
        elif self.current_lead and not self.current_lead.demo_url:
            if self.current_position > 10:
                return 2  # V, M (queued)
            else:
                return 1  # V only (generating)
        return 0

    def _execute_selected_action(self):
        """Execute the currently selected action."""
        if not self.current_lead:
            return

        # If no demo yet: V (Google Maps) always available, M (move) for queued
        if not self.current_lead.demo_url:
            if self.selected_action == 0:
                self._handle_view_google_maps()
            elif self.current_position > 10 and self.selected_action == 1:
                self._boost_lead_priority()
                self.console.print("[green]Lead moved to queue position 1.[/green]")
            return

        # Actions when demo exists: 1-15 (indices 0-14), plus optional 16 for retry enrichment
        actions = [
            self._handle_call_with_quo,
            self._handle_open_local_demo,
            self._handle_open_demo,
            self._handle_view_google_maps,
            self._handle_sold,
            self._handle_rejected,
            self._handle_ignored,
            self._handle_later,
            self._handle_edit_with_codex,
            self._handle_edit_with_claude,
            self._handle_edit_variants,
            self._handle_edit_owner_email,
            self._handle_retire_variant,
            self._handle_push_to_discord,
            self._handle_sync_cloudflare,
        ]
        # Add retry enrichment if there are failed enrichments
        if self._count_failed_enrichments() > 0:
            actions.append(self._handle_retry_all_enrichments)
        if 0 <= self.selected_action < len(actions):
            actions[self.selected_action]()

    def _handle_input(self) -> bool:
        """Handle user input. Returns False if user wants to exit."""
        self.console.print()
        self.console.print("[dim]←/→ browse leads, ↑/↓ select action, 1-16 quick select (type 10-16 quickly), Enter confirm, Esc back[/dim] ", end="")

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

        # Number keys select the action (don't execute)
        key_to_action = {
            '1': 0,
            '2': 1,
            '3': 2,
            '4': 3,
            '5': 4,
            '6': 5,
            '7': 6,
            '8': 7,
            '9': 8,
            '10': 9,
            '11': 10,
            '12': 11,
            '13': 12,
            '14': 13,
            '15': 14,
            '16': 15,
        }
        if self.current_lead.demo_url and choice in key_to_action:
            self.selected_action = key_to_action[choice]
            return True
        elif not self.current_lead.demo_url:
            # No demo yet - 1 for Google Maps, 2 for move to queue (if queued)
            if choice == '1':
                self.selected_action = 0  # 1 is first option when no demo
                return True
            elif self.current_position > 10 and choice == '2':
                self.selected_action = 1  # 2 is second option when queued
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
                # Flush any buffered input before display
                try:
                    import msvcrt
                    while msvcrt.kbhit():
                        msvcrt.getch()
                except ImportError:
                    pass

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
        hosting_service=None,
        discord_webhook_url: str = None,
        config=None
    ):
        self.db = db
        self.business_type = business_type
        self.demo_service = demo_service
        self.hosting_service = hosting_service
        self.discord_webhook_url = discord_webhook_url
        self.config = config
        self.console = Console()

        # Get sort preference from config
        sort_ascending = config.get(f'sort_ascending_{business_type.name}', False) if config else False
        self.lead_repo = LeadRepository(db, business_type.name, sort_ascending=sort_ascending)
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

        # Cache for agent count to avoid subprocess calls on every display
        self._cached_agent_count = 0
        self._agent_count_last_updated = 0.0
        self._agent_count_cache_ttl = 2.0  # Refresh every 2 seconds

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

    def _count_running_agents(self) -> int:
        """Count all running Claude/Codex processes system-wide (cached)."""
        # Return cached value if still fresh
        now = time.time()
        if now - self._agent_count_last_updated < self._agent_count_cache_ttl:
            return self._cached_agent_count

        # Cache expired, refresh count
        try:
            if os.name == 'nt':
                # Windows: use tasklist
                result = subprocess.run(
                    ['tasklist', '/FI', 'IMAGENAME eq claude.exe', '/FO', 'CSV', '/NH'],
                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=2
                )
                claude_count = len([line for line in result.stdout.strip().split('\n') if line and 'claude' in line.lower()])

                result = subprocess.run(
                    ['tasklist', '/FI', 'IMAGENAME eq codex.exe', '/FO', 'CSV', '/NH'],
                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=2
                )
                codex_count = len([line for line in result.stdout.strip().split('\n') if line and 'codex' in line.lower()])

                self._cached_agent_count = claude_count + codex_count
            else:
                # Unix: use pgrep
                claude_count = 0
                codex_count = 0
                try:
                    result = subprocess.run(['pgrep', '-c', 'claude'], capture_output=True, text=True, timeout=2)
                    claude_count = int(result.stdout.strip()) if result.returncode == 0 else 0
                except:
                    pass
                try:
                    result = subprocess.run(['pgrep', '-c', 'codex'], capture_output=True, text=True, timeout=2)
                    codex_count = int(result.stdout.strip()) if result.returncode == 0 else 0
                except:
                    pass
                self._cached_agent_count = claude_count + codex_count
        except:
            # Fallback to tracking spawned processes only
            count = 0
            for proc in self._spawned_processes:
                if proc.poll() is None:
                    count += 1
            self._cached_agent_count = count

        self._agent_count_last_updated = now
        return self._cached_agent_count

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
            # Transform localhost URL to live URL for display
            display_url = lead.demo_url
            if self.config and hasattr(self.config, 'transform_demo_url'):
                display_url = self.config.transform_demo_url(lead.demo_url)
            table.add_row("Demo URL:", f"[link={display_url}]{display_url}[/link]")
        else:
            table.add_row("Demo URL:", "[dim]N/A[/dim]")

        # Show sync status if demo exists
        if lead.demo_id:
            demo = self.demo_repo.get_by_id(lead.demo_id)
            if demo:
                if demo.synced_at is not None:
                    table.add_row("Live Server:", "[green]✓ Synced[/green]")
                else:
                    table.add_row("Live Server:", "[red]✗ Not synced[/red]")

        # Show enrichment status
        if lead.is_enriched:
            table.add_row("Enriched:", "[green]✓ Success[/green]")
        elif not lead.google_maps_url:
            table.add_row("Enriched:", "[dim]N/A (no Google Maps URL)[/dim]")
        elif lead.demo_url:
            table.add_row("Enriched:", "[red]✗ Failed[/red]")
        else:
            table.add_row("Enriched:", "[yellow]Pending[/yellow]")

        # Show current variant being used (from the lead's actual demo, not queue position)
        primary_demo = self.demo_repo.get_primary_for_lead(lead.id) if lead.demo_id else None
        if primary_demo:
            current_variant = self.variant_repo.get_by_id(primary_demo.template_variant_id)
            if current_variant:
                table.add_row("Using variant:", f"[yellow]{current_variant.variant_name}[/yellow]")
        else:
            # Fallback to queue position 1 if no demo
            current_variant = self.variant_repo.db.fetchone(f"""
                SELECT variant_name FROM template_variants_{self.business_type.name}
                WHERE queue_position = 1
            """)
            if current_variant:
                table.add_row("Using variant:", f"[yellow]{current_variant['variant_name']}[/yellow]")

        # Show available variants count (all non-retired)
        available_variants = self.variant_repo.db.fetchone(f"""
            SELECT COUNT(*) as count FROM template_variants_{self.business_type.name}
            WHERE status != 'retired'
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

        # Show payment information if available
        if lead.stripe_payment_link or lead.stripe_payment_link_discount:
            table.add_row("", "")  # Blank row for spacing
            if lead.stripe_payment_link:
                table.add_row("Payment (Std):", f"[link={lead.stripe_payment_link}]{lead.stripe_payment_link}[/link]")
            if lead.stripe_payment_link_discount:
                table.add_row("Payment (Disc):", f"[link={lead.stripe_payment_link_discount}]{lead.stripe_payment_link_discount}[/link]")

            if lead.setup_fee_paid:
                table.add_row("Setup Fee:", "[green]✓ Paid[/green]")
            else:
                table.add_row("Setup Fee:", "[yellow]Pending[/yellow]")

            if lead.subscription_status:
                status_colors = {
                    'active': 'green',
                    'trialing': 'cyan',
                    'past_due': 'yellow',
                    'canceled': 'red',
                    'unpaid': 'red',
                }
                status_color = status_colors.get(lead.subscription_status, 'white')
                table.add_row("Subscription:", f"[{status_color}]{lead.subscription_status.title()}[/{status_color}]")

            if lead.last_payment_failed:
                table.add_row("Last Payment:", "[red]Failed[/red]")
            elif lead.last_payment_date:
                table.add_row("Last Payment:", f"[green]{lead.last_payment_date}[/green]")

        title = f"[Follow-Up] #{self.current_index + 1} of {self.total_follow_ups}"
        return Panel(table, title=title, box=box.ROUNDED, padding=(1, 2))

    def _create_shortcuts_panel(self) -> Panel:
        """Create shortcuts panel for follow-up mode with highlighting."""
        table = Table(show_header=False, box=None, padding=(0, 1))
        table.add_column("Key", width=5)
        table.add_column("Action", width=15)

        shortcuts = [
            ("1", "Call with Quo", "white"),
            ("2", "Open Local Demo", "white"),
            ("3", "Open Live Demo", "white"),
            ("4", "Open Google Maps Listing", "white"),
            ("5", "Mark as Sold", "green"),
            ("6", "Mark as Rejected", "red"),
            ("7", "Mark as Ignored", "grey62"),
            ("8", "Edit with Codex", "purple"),
            ("9", "Edit with Claude", "purple"),
            ("10", "Edit Contact Email", "purple"),
            ("11", "Sync with webserver", "bright_cyan"),
            ("12", "Push lead info", "bright_cyan"),
        ]

        for i, (key, action, color) in enumerate(shortcuts):
            if i == self.selected_action:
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

        self.console.print(self._create_follow_up_panel())
        self.console.print()
        self.console.print(self._create_shortcuts_panel())

        # Show running Claude/Codex processes count
        running_count = self._count_running_agents()
        self.console.print()
        if running_count > 3:
            color = "red"
        elif running_count == 3:
            color = "yellow"
        elif running_count >= 1:
            color = "white"
        else:
            color = "dim"
        self.console.print(f"[{color}]Active agentic processes: {running_count}[/{color}]")

    def _get_keypress(self) -> str:
        """Get a single keypress."""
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
            if key.isdigit() and key == b'1':
                start_time = time.time()
                while time.time() - start_time < 0.35:
                    if msvcrt.kbhit():
                        key2 = msvcrt.getch()
                        if key2.isdigit():
                            return (key + key2).decode('utf-8', errors='ignore')
                        return key.decode('utf-8', errors='ignore')
                    time.sleep(0.01)
            return key.decode('utf-8', errors='ignore').lower()
        except ImportError:
            return input().strip().lower()

    def _handle_open_demo(self):
        """Open local (localhost) demo URL in browser."""
        if not self.current_lead or not self.current_lead.demo_id:
            self.console.print("[yellow]No demo available for this lead.[/yellow]")
            return

        demo = self.demo_repo.get_by_id(self.current_lead.demo_id)
        if demo and demo.slug and self.hosting_service:
            if self.hosting_service.ensure_running():
                base_slug = demo.slug.replace('-backup', '')
                url = self.hosting_service.get_demo_url(base_slug)
                self.console.print(f"[cyan]Opening {url}[/cyan]")
                self.hosting_service.open_demo(url)
                return
            self.console.print("[yellow]Local demo server is not running.[/yellow]")

        if demo and demo.output_folder:
            from pathlib import Path
            demo_index = Path(demo.output_folder) / "index.html"
            if demo_index.exists():
                self.console.print(f"[cyan]Opening {demo_index}[/cyan]")
                open_in_browser(demo_index.as_uri())

    def _handle_open_live_demo(self):
        """Open live (deployed) demo URL in browser."""
        if self.current_lead.demo_url:
            url = self.current_lead.demo_url
            # Transform localhost URL to live URL
            if self.config and hasattr(self.config, 'transform_demo_url'):
                url = self.config.transform_demo_url(url)
            self.console.print(f"[cyan]Opening {url}[/cyan]")
            open_in_browser(url)
        else:
            self.console.print("[yellow]No demo URL available for this lead.[/yellow]")

    def _handle_view_google_maps(self):
        """Open Google Maps listing in browser."""
        if self.current_lead.google_maps_url:
            import re
            url = self.current_lead.google_maps_url
            # Force English language by replacing hl= parameter
            if 'hl=' in url:
                url = re.sub(r'hl=[a-z]{2}(-[A-Z]{2})?', 'hl=en', url)
            elif '?' in url:
                url += '&hl=en'
            else:
                url += '?hl=en'
            self.console.print(f"[cyan]Opening Google Maps listing[/cyan]")
            open_in_browser(url)
        else:
            self.console.print("[yellow]No Google Maps URL available for this lead.[/yellow]")

    def _handle_call_with_quo(self):
        """Start a call via Quo (OpenPhone) deep link."""
        if not self.current_lead.phone:
            self.console.print("[yellow]No phone number available for this lead.[/yellow]")
            return

        # Strip to digits only for the deep link
        digits = ''.join(c for c in self.current_lead.phone if c.isdigit())
        if not digits:
            self.console.print("[yellow]Invalid phone number.[/yellow]")
            return

        url = f"openphone://dial?number={digits}&action=call"
        self.console.print(f"[cyan]Calling {self.current_lead.phone} via Quo...[/cyan]")
        try:
            os.startfile(url)
        except Exception as e:
            self.console.print(f"[red]Failed to open Quo: {e}[/red]")
            self.console.print("[dim]Make sure Quo (OpenPhone) is installed.[/dim]")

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

        self.demo_repo.mark_unsynced(self.current_lead.demo_id)
        self.console.print(f"[cyan]Launching Codex in {demo_path}...[/cyan]")

        try:
            if os.name == 'nt':
                proc = subprocess.Popen(
                    ["cmd", "/k", "codex", "--yolo", "--search"],
                    cwd=str(demo_path),
                    creationflags=subprocess.CREATE_NEW_CONSOLE
                )
            else:
                proc = subprocess.Popen(
                    ["codex", "--yolo", "--search"],
                    cwd=str(demo_path),
                    start_new_session=True
                )
            self._spawned_processes.append(proc)
            self.console.print("[green]Codex launched in new terminal.[/green]")
            self.console.print("[yellow]Remember: Press [10] to deploy when done editing![/yellow]")
        except Exception as e:
            self.console.print(f"[red]Failed to launch Codex: {e}[/red]")

    def _handle_edit_with_claude(self):
        """Spawn Claude CLI in the demo's directory."""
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

        self.demo_repo.mark_unsynced(self.current_lead.demo_id)
        self.console.print(f"[cyan]Launching Claude in {demo_path}...[/cyan]")

        try:
            if os.name == 'nt':
                proc = subprocess.Popen(
                    ["cmd", "/k", "claude", "--dangerously-skip-permissions"],
                    cwd=str(demo_path),
                    creationflags=subprocess.CREATE_NEW_CONSOLE
                )
            else:
                proc = subprocess.Popen(
                    ["claude", "--dangerously-skip-permissions"],
                    cwd=str(demo_path),
                    start_new_session=True
                )
            self._spawned_processes.append(proc)
            self.console.print("[green]Claude launched in new terminal.[/green]")
            self.console.print("[yellow]Remember: Press [10] to deploy when done editing![/yellow]")
        except Exception as e:
            self.console.print(f"[red]Failed to launch Claude: {e}[/red]")

    def _handle_sync_cloudflare(self):
        """Sync output folder to Cloudflare Pages."""
        from ..deploy.cloudflare import CloudflareDeployer

        if not self.config:
            self.console.print("[yellow]Config not available.[/yellow]")
            return

        if not self.config.cloudflare_project:
            self.console.print("[yellow]Cloudflare not configured. Go to main menu option [9].[/yellow]")
            return

        self.console.print("[cyan]Syncing to Cloudflare Pages...[/cyan]")

        deployer = CloudflareDeployer(
            project_name=self.config.cloudflare_project,
            output_dir=self.config.demos_dir,
            public_url=self.config.public_base_url
        )
        result = deployer.deploy()

        if result.success:
            self.demo_repo.mark_all_synced()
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
        business_name = lead.business_name

        # Transform URL
        demo_url = lead.demo_url or "N/A"
        if lead.demo_url and self.config and hasattr(self.config, 'transform_demo_url'):
            demo_url = self.config.transform_demo_url(lead.demo_url)

        # Build embed
        embed = {
            "title": business_name,
            "color": 0x00ff00,  # Green
            "fields": [
                {"name": "Phone", "value": lead.phone or "N/A", "inline": True},
                {"name": "City", "value": lead.city or "N/A", "inline": True},
            ]
        }

        if lead.demo_url:
            embed["fields"].append({"name": "Demo", "value": demo_url, "inline": False})

        if lead.stripe_payment_link or lead.stripe_payment_link_discount:
            if lead.stripe_payment_link:
                embed["fields"].append({"name": "Payment (Standard)", "value": lead.stripe_payment_link, "inline": False})
            if lead.stripe_payment_link_discount:
                embed["fields"].append({"name": "Payment (Discount)", "value": lead.stripe_payment_link_discount, "inline": False})

        # Add message templates
        text_spoke = f"Hey— Josh here.\nHere's the website link we just talked about:\n{demo_url}\nLet me know what you think — I can make adjustments if needed."

        text_cold = f"Hi, this is Josh.\nI came across {business_name} on Google and noticed there wasn't a website linked, so I put together a demo site to show what one could look like for the business.\n\nHere's the link if you'd like to take a look:\n{demo_url}\n\nIf you have any feedback, I can make adjustments.\n\nIf you'd prefer not to receive texts, just reply STOP."

        email_spoke = f"Subject: Website we just discussed\n\nHi,\n\nGreat speaking with you just now.\nHere's the link to the website we discussed for {business_name}:\n{demo_url}\n\nLet me know what you think — I can make adjustments if needed.\n\nBest,\nJosh"

        email_cold = f"Subject: Website demo for {business_name}\n\nHello,\n\nI came across {business_name} on Google and didn't see a website linked on the listing, so I put together a demo site to show what one could look like for your business.\n\nHere's the link:\n{demo_url}\n\nIf you have any feedback, I can make adjustments.\n\nBest,\nJosh"

        embed["fields"].append({"name": "📱 Text (spoke to owner)", "value": f"```{text_spoke}```", "inline": False})
        embed["fields"].append({"name": "📱 Text (cold)", "value": f"```{text_cold}```", "inline": False})
        embed["fields"].append({"name": "📧 Email (spoke to owner)", "value": f"```{email_spoke}```", "inline": False})
        embed["fields"].append({"name": "📧 Email (cold)", "value": f"```{email_cold}```", "inline": False})
        embed["fields"].append({"name": "📞 Call Script", "value": "https://docs.google.com/document/d/1VFbpSF5FsJJSJ0gPFw5GutZNDwvzc5rGdNT24nKPiAE/edit?usp=sharing", "inline": False})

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

    def _handle_edit_owner_email(self):
        """Edit the owner.txt file for this demo's contact form."""
        if not self.current_lead.demo_id:
            self.console.print("[yellow]No demo available for this lead.[/yellow]")
            return

        demo = self.demo_repo.get_by_id(self.current_lead.demo_id)
        if not demo or not demo.output_folder:
            self.console.print("[yellow]Demo folder not found.[/yellow]")
            return

        demo_path = Path(demo.output_folder)
        owner_file = demo_path / "owner.txt"

        # Show current email if exists
        current_email = ""
        if owner_file.exists():
            current_email = owner_file.read_text().strip()
            self.console.print(f"[dim]Current email: {current_email}[/dim]")

        # Prompt for new email
        new_email = Prompt.ask("Enter owner email", default=current_email)

        if new_email.strip():
            if new_email.strip() != current_email:
                owner_file.write_text(new_email.strip())
                self.demo_repo.mark_unsynced(self.current_lead.demo_id)
                self.console.print(f"[green]Updated owner.txt to: {new_email.strip()}[/green]")
            else:
                self.console.print("[dim]No changes made.[/dim]")
        else:
            self.console.print("[yellow]No email entered, keeping existing value.[/yellow]")

    def _handle_sold(self):
        """Mark lead as sold."""
        if not Confirm.ask("Are you sure you want to mark lead as SOLD?", default=False):
            self.console.print("[dim]Cancelled.[/dim]")
            return
        notes = Prompt.ask("Notes (optional)", default="")
        if self.status_manager.mark_sold(self.current_lead.id, notes or None):
            self.console.print("[green]Marked as SOLD![/green]")

    def _handle_rejected(self):
        """Mark lead as rejected."""
        if not Confirm.ask("Are you sure you want to mark lead as REJECTED?", default=False):
            self.console.print("[dim]Cancelled.[/dim]")
            return
        notes = Prompt.ask("Notes (optional)", default="")
        if self.status_manager.mark_rejected(self.current_lead.id, notes or None):
            self.console.print("[red]Marked as REJECTED.[/red]")

    def _handle_ignored(self):
        """Mark lead as ignored."""
        if not Confirm.ask("Are you sure you want to mark lead as IGNORED?", default=False):
            self.console.print("[dim]Cancelled.[/dim]")
            return
        notes = Prompt.ask("Notes (optional)", default="")
        self.lead_repo.mark_ignored(self.current_lead.id, notes or None)
        self.console.print("[grey62]Marked as IGNORED.[/grey62]")

    def _execute_selected_action(self):
        """Execute the currently selected action."""
        if not self.current_lead:
            return

        # Actions: 1-12 (indices 0-11)
        actions = [
            self._handle_call_with_quo,
            self._handle_open_demo,
            self._handle_open_live_demo,
            self._handle_view_google_maps,
            self._handle_sold,
            self._handle_rejected,
            self._handle_ignored,
            self._handle_edit_with_codex,
            self._handle_edit_with_claude,
            self._handle_edit_owner_email,
            self._handle_sync_cloudflare,
            self._handle_push_to_discord,
        ]
        if 0 <= self.selected_action < len(actions):
            actions[self.selected_action]()

    def _get_keypress_with_refresh(self) -> str:
        """Get keypress while polling for agent count updates."""
        import time
        try:
            import msvcrt
            last_check = time.time()
            # Track agent count for periodic refresh
            old_agent_count = self._cached_agent_count

            while True:
                # Check if key is available
                if msvcrt.kbhit():
                    return self._get_keypress()

                # Every 2 seconds, check for updates
                if time.time() - last_check >= 2.0:
                    last_check = time.time()
                    # Check if agent count changed (force cache refresh)
                    new_agent_count = self._count_running_agents()
                    if new_agent_count != old_agent_count:
                        old_agent_count = new_agent_count
                        return '_refresh'

                time.sleep(0.05)  # Small sleep to avoid busy-waiting
        except ImportError:
            return input().strip().lower()

    def _handle_input(self) -> bool:
        """Handle user input."""
        self.console.print()
        self.console.print("[dim]←/→ browse leads, ↑/↓ select action, Enter confirm, Esc back[/dim] ", end="")

        choice = self._get_keypress_with_refresh()
        if choice == '_refresh':
            return True  # Redisplay with updated agent count
        self.console.print()

        # Lead navigation with left/right
        if choice == 'left':
            self._navigate(-1)
            return True
        elif choice == 'right':
            self._navigate(1)
            return True

        # Action selection with up/down
        action_count = 12  # 1-12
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

        # Number keys select the action (don't execute)
        key_to_action = {'1': 0, '2': 1, '3': 2, '4': 3, '5': 4, '6': 5, '7': 6, '8': 7, '9': 8, '10': 9, '11': 10, '12': 11}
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
                # Flush any buffered input before display
                try:
                    import msvcrt
                    while msvcrt.kbhit():
                        msvcrt.getch()
                except ImportError:
                    pass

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
