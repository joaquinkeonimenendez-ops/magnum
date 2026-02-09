"""Reusable UI components for terminal interface."""

from typing import Optional

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich import box

from ..database.models import Lead, LeadStatus


def get_current_variant_name(db, business_type: str) -> Optional[str]:
    """Get the name of the current variant (queue_position=1)."""
    from ..database.repository import TemplateVariantRepository
    variant_repo = TemplateVariantRepository(db, business_type)
    current = variant_repo.get_active()
    return current.variant_name if current else None


def create_header(business_type: str) -> Panel:
    """Create the application header panel."""
    header_text = Text()
    header_text.append("Current business type: ", style="dim")
    header_text.append(business_type.replace('_', ' ').title(), style="bold yellow")

    return Panel(header_text, box=box.ROUNDED, padding=(0, 2))


def create_lead_panel(lead: Lead, position: int, total: int, business_type: str, available_variants: int = None, current_variant_name: str = None, is_generating: bool = False, demo_url_override: str = None, is_synced: bool = None) -> Panel:
    """Create a panel displaying lead details."""
    table = Table(show_header=False, box=None, padding=(0, 2))
    table.add_column("Label", style="bold cyan", width=15)
    table.add_column("Value")

    table.add_row("Business:", lead.business_name)
    table.add_row("City:", lead.city)

    if lead.rating:
        stars = "★" * int(lead.rating) + "☆" * (5 - int(lead.rating))
        rating_str = f"{lead.rating} {stars} ({lead.review_count} reviews)"
    else:
        rating_str = f"No rating ({lead.review_count} reviews)"
    table.add_row("Rating:", rating_str)

    table.add_row("Phone:", lead.phone or "[dim]N/A[/dim]")
    table.add_row("Address:", lead.address or "[dim]N/A[/dim]")
    if lead.google_maps_url:
        table.add_row("Google Maps:", f"[link={lead.google_maps_url}]{lead.google_maps_url}[/link]")
    table.add_row("Priority:", f"{lead.priority_score:.2f}")

    display_url = demo_url_override or lead.demo_url
    if display_url:
        table.add_row("Demo URL:", f"[link={display_url}]{display_url}[/link]")
    else:
        if position <= 10:
            table.add_row("Demo URL:", f"[dim]Generating... (Buffer position {position})[/dim]")
        else:
            table.add_row("Demo URL:", f"[dim]Queued (Position {position - 10})[/dim]")

    # Show sync status if demo exists
    if is_synced is not None:
        if is_synced:
            table.add_row("Live Server:", "[green]✓ Synced[/green]")
        else:
            table.add_row("Live Server:", "[red]✗ Not synced[/red]")

    # Show enrichment status
    if lead.is_enriched:
        table.add_row("Enriched:", "[green]✓ Success[/green]")
    elif not lead.google_maps_url:
        table.add_row("Enriched:", "[dim]N/A (no Google Maps URL)[/dim]")
    elif lead.demo_url:
        # Demo exists but not enriched = enrichment failed
        table.add_row("Enriched:", "[red]✗ Failed[/red]")
    else:
        table.add_row("Enriched:", "[yellow]Pending[/yellow]")

    # Show current variant being used and available variants count
    if current_variant_name is not None:
        table.add_row("Using variant:", f"[yellow]{current_variant_name}[/yellow]")
    if available_variants is not None:
        variant_display = f"{available_variants}/10"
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

        # Show payment status indicators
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

    # Show ignore history if lead has been ignored before
    if lead.ignore_count > 0:
        table.add_row("", "")  # Blank row for spacing
        table.add_row("Ignored:", f"[grey70]{lead.ignore_count} time(s)[/grey70]")
        if lead.ignore_history:
            for i, timestamp in enumerate(lead.ignore_history[-3:], 1):  # Show last 3
                table.add_row("", f"[dim]  {timestamp}[/dim]")

    title = f"[{business_type.replace('_', ' ').title()}] Lead #{position} of {total}"
    return Panel(table, title=title, box=box.ROUNDED, padding=(1, 2))


def create_shortcuts_panel(has_demo: bool = True, position: int = 0, selected: int = 0, failed_enrichment_count: int = 0) -> Panel:
    """Create a panel showing available keyboard shortcuts with highlighting."""
    table = Table(show_header=False, box=None, padding=(0, 1))
    table.add_column("Key", width=5)
    table.add_column("Action", width=35)

    if has_demo:
        shortcuts = [
            ("1", "Call with Quo", "white"),
            ("2", "Open Local Demo", "white"),
            ("3", "Open Live Demo", "white"),
            ("4", "Open Google Maps Listing", "white"),
            ("5", "Mark as Sold", "green"),
            ("6", "Mark as Rejected", "red"),
            ("7", "Mark as Ignored", "grey62"),
            ("8", "Mark as Follow-up", "blue"),
            ("9", "Edit with Codex", "purple"),
            ("10", "Edit with Claude", "purple"),
            ("11", "Edit Variants", "purple"),
            ("12", "Edit Contact Email", "purple"),
            ("13", "Retire Current Variant", "bright_cyan"),
            ("14", "Push lead info", "bright_cyan"),
            ("15", "Sync with webserver", "bright_cyan"),
        ]
        # Add retry enrichment option if there are failed enrichments
        if failed_enrichment_count > 0:
            shortcuts.append(("16", f"Retry Failed Enrichments ({failed_enrichment_count})", "yellow"))
        for i, (key, action, color) in enumerate(shortcuts):
            if i == selected:
                table.add_row(f"[black on bright_cyan]\\[{key}][/black on bright_cyan]", f"[black on bright_cyan]{action}[/black on bright_cyan]")
            else:
                table.add_row(f"[{color}]\\[{key}][/{color}]", f"[{color}]{action}[/{color}]")
    elif position <= 10:
        # Generating (buffer positions 1-10) - can still view Google Maps
        shortcuts = [
            ("1", "Open Google Maps Listing", "white"),
        ]
        for i, (key, action, color) in enumerate(shortcuts):
            if i == selected:
                table.add_row(f"[black on bright_cyan]\\[{key}][/black on bright_cyan]", f"[black on bright_cyan]{action}[/black on bright_cyan]")
            else:
                table.add_row(f"[{color}]\\[{key}][/{color}]", f"[{color}]{action}[/{color}]")
        table.add_row("", "[dim]Wait for demosite to finish generating[/dim]")
    else:
        # Queued (positions 11+) - can move to top or view Google Maps
        shortcuts = [
            ("1", "Open Google Maps Listing", "white"),
            ("2", "Move to Queue #1", "yellow"),
        ]
        for i, (key, action, color) in enumerate(shortcuts):
            if i == selected:
                table.add_row(f"[black on bright_cyan]\\[{key}][/black on bright_cyan]", f"[black on bright_cyan]{action}[/black on bright_cyan]")
            else:
                table.add_row(f"[{color}]\\[{key}][/{color}]", f"[{color}]{action}[/{color}]")

    return Panel(table, title="Actions (↑/↓ select, Enter confirm)", box=box.ROUNDED, padding=(0, 1))


def create_stats_table(stats: dict) -> Table:
    """Create a table showing lead statistics."""
    table = Table(title="Lead Statistics", box=box.ROUNDED)
    table.add_column("Status", style="cyan")
    table.add_column("Count", justify="right")
    table.add_column("Percentage", justify="right")

    total = stats.get('total', 0)
    inactive = stats.get('inactive', 0)

    status_order = ['new', 'sold', 'rejected', 'ignored', 'follow_up']
    status_colors = {
        'new': 'white',
        'sold': 'green',
        'rejected': 'red',
        'follow_up': 'blue',
        'ignored': 'grey62',
    }
    status_labels = {
        'new': 'Qualified',
        'sold': 'Sold',
        'rejected': 'Rejected',
        'follow_up': 'Follow Up',
        'ignored': 'Ignored',
    }

    for status in status_order:
        count = stats.get(status, 0)
        pct = (count / total * 100) if total > 0 else 0
        color = status_colors.get(status, 'white')
        label = status_labels.get(status, status.replace('_', ' ').title())
        table.add_row(
            f"[{color}]{label}[/{color}]",
            str(count),
            f"{pct:.1f}%"
        )

    # Always show unqualified count for clarity
    pct = (inactive / total * 100) if total > 0 else 0
    table.add_row(
        "[magenta]Unqualified[/magenta]",
        str(inactive),
        f"{pct:.1f}%"
    )

    table.add_row("[bold]Total[/bold]", f"[bold]{total}[/bold]", "100%")

    return table


def create_follow_up_table(leads: list) -> Table:
    """Create a table showing follow-up leads."""
    table = Table(title="Follow-ups", box=box.ROUNDED)
    table.add_column("#", style="dim", width=4)
    table.add_column("Business", style="cyan")
    table.add_column("Phone")
    table.add_column("City")

    for i, lead in enumerate(leads, 1):
        table.add_row(str(i), lead.business_name, lead.phone or "N/A", lead.city or "N/A")

    return table


def create_sold_table(leads: list) -> Table:
    """Create a table showing sold leads."""
    table = Table(title="Sold Websites", box=box.ROUNDED)
    table.add_column("#", style="dim", width=4)
    table.add_column("Business", style="green")
    table.add_column("City")
    table.add_column("Subscription", style="cyan")
    table.add_column("Setup Fee")

    for i, lead in enumerate(leads, 1):
        sub_status = lead.subscription_status or "N/A"
        setup_fee = "[green]Paid[/green]" if lead.setup_fee_paid else "[yellow]Pending[/yellow]"
        table.add_row(str(i), lead.business_name, lead.city or "N/A", sub_status, setup_fee)

    return table


def format_status_badge(status: LeadStatus) -> str:
    """Format a status as a colored badge."""
    colors = {
        LeadStatus.NEW: 'white',
        LeadStatus.SOLD: 'green',
        LeadStatus.REJECTED: 'red',
        LeadStatus.FOLLOW_UP: 'blue',
        LeadStatus.IGNORED: 'grey62',
    }
    color = colors.get(status, 'white')
    return f"[{color}]{status.value.replace('_', ' ').upper()}[/{color}]"


def clear_screen(console: Console) -> None:
    """Clear the terminal screen."""
    console.clear()


def print_divider(console: Console, char: str = "─") -> None:
    """Print a horizontal divider."""
    console.print(char * console.width, style="dim")
