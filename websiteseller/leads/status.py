"""Lead status management and transitions."""

from datetime import date, timedelta
from typing import Optional
import logging

from ..database.models import Lead, LeadStatus
from ..database.repository import (
    LeadRepository,
    TemplateVariantRepository,
    DemoRepository,
    VariantGenerationQueueRepository,
)

logger = logging.getLogger(__name__)


class StatusManager:
    """Manages lead status transitions and validation."""

    # Valid status transitions
    VALID_TRANSITIONS = {
        LeadStatus.NEW: [
            LeadStatus.SOLD,
            LeadStatus.REJECTED,
            LeadStatus.IGNORED,
            LeadStatus.FOLLOW_UP,
        ],
        LeadStatus.IGNORED: [
            LeadStatus.SOLD,
            LeadStatus.REJECTED,
            LeadStatus.FOLLOW_UP,
            LeadStatus.NEW,
        ],
        LeadStatus.FOLLOW_UP: [
            LeadStatus.SOLD,
            LeadStatus.REJECTED,
            LeadStatus.IGNORED,
            LeadStatus.NEW,
        ],
        LeadStatus.SOLD: [],  # Final state
        LeadStatus.REJECTED: [LeadStatus.NEW],  # Can be re-opened
    }

    def __init__(
        self,
        repository: LeadRepository,
        variant_repo: Optional[TemplateVariantRepository] = None,
        demo_repo: Optional[DemoRepository] = None,
        queue_repo: Optional[VariantGenerationQueueRepository] = None,
    ):
        self.repository = repository
        self.variant_repo = variant_repo
        self.demo_repo = demo_repo
        self.queue_repo = queue_repo

    def can_transition(self, lead: Lead, new_status: LeadStatus) -> bool:
        """Check if a status transition is valid."""
        if lead.status == new_status:
            return False
        return new_status in self.VALID_TRANSITIONS.get(lead.status, [])

    def mark_sold(self, lead_id: int, notes: Optional[str] = None) -> bool:
        """Mark a lead as sold. Also retires the variant and queues a replacement."""
        lead = self.repository.get_by_id(lead_id)
        if not lead or not self.can_transition(lead, LeadStatus.SOLD):
            return False

        self.repository.update_status(lead_id, LeadStatus.SOLD, notes=notes)

        # Handle variant lifecycle - retire the variant
        if lead.demo_id and self.demo_repo and self.variant_repo:
            demo = self.demo_repo.get_by_id(lead.demo_id)
            if demo and demo.template_variant_id:
                # Retire the variant (it's been sold)
                self.variant_repo.retire_variant(demo.template_variant_id)
                logger.info(f"Retired variant {demo.template_variant_id} after sale")

                # Queue a replacement variant
                if self.queue_repo:
                    from ..agents.claude_runner import VARIANT_STYLES
                    # Get current variant count to determine next style
                    variant_count = self.variant_repo.count()
                    style_index = variant_count % len(VARIANT_STYLES)
                    variant_name = f"{VARIANT_STYLES[style_index].name}_replacement_{variant_count}"

                    self.queue_repo.enqueue(
                        business_type=self.repository.business_type,
                        variant_name=variant_name,
                        style_index=style_index,
                    )
                    logger.info(f"Queued replacement variant {variant_name}")

        return True

    def mark_rejected(self, lead_id: int, notes: Optional[str] = None) -> bool:
        """Mark a lead as rejected. Returns variant to pool."""
        lead = self.repository.get_by_id(lead_id)
        if not lead or not self.can_transition(lead, LeadStatus.REJECTED):
            return False

        self.repository.update_status(lead_id, LeadStatus.REJECTED, notes=notes)

        # Return variant to pool
        self._return_variant_to_pool(lead)

        return True

    def mark_ignored(self, lead_id: int, notes: Optional[str] = None) -> bool:
        """Mark a lead as ignored. Returns variant to pool."""
        lead = self.repository.get_by_id(lead_id)
        if not lead or not self.can_transition(lead, LeadStatus.IGNORED):
            return False

        self.repository.update_status(lead_id, LeadStatus.IGNORED, notes=notes)

        # Return variant to pool
        self._return_variant_to_pool(lead)

        return True

    def _return_variant_to_pool(self, lead: Lead) -> None:
        """Return a lead's variant back to the available pool."""
        if not lead.demo_id or not self.demo_repo or not self.variant_repo:
            return

        demo = self.demo_repo.get_by_id(lead.demo_id)
        if demo and demo.template_variant_id:
            if self.variant_repo.return_to_pool(demo.template_variant_id):
                logger.info(f"Returned variant {demo.template_variant_id} to pool")
            else:
                logger.debug(f"Variant {demo.template_variant_id} was not in_use")

    def mark_follow_up(self, lead_id: int, notes: Optional[str] = None) -> bool:
        """Mark a lead for follow-up."""
        lead = self.repository.get_by_id(lead_id)
        if not lead or not self.can_transition(lead, LeadStatus.FOLLOW_UP):
            return False

        self.repository.update_status(lead_id, LeadStatus.FOLLOW_UP, notes=notes)
        return True

    def reset_to_new(self, lead_id: int, notes: Optional[str] = None) -> bool:
        """Reset a lead back to new."""
        lead = self.repository.get_by_id(lead_id)
        if not lead or not self.can_transition(lead, LeadStatus.NEW):
            return False

        self.repository.update_status(lead_id, LeadStatus.NEW, notes=notes)
        return True


def parse_follow_up_date(input_str: str, default_days: int = 3) -> date:
    """
    Parse a follow-up date from user input.

    Supports:
    - "tomorrow" or "t"
    - "next week" or "nw"
    - Number of days (e.g., "3" for 3 days from now)
    - Date string (e.g., "2024-01-15")
    """
    input_str = input_str.strip().lower()

    if input_str in ('tomorrow', 't', '1'):
        return date.today() + timedelta(days=1)

    if input_str in ('next week', 'nw', 'nextweek'):
        return date.today() + timedelta(days=7)

    if input_str in ('', 'default', 'd'):
        return date.today() + timedelta(days=default_days)

    # Try parsing as number of days
    try:
        days = int(input_str)
        return date.today() + timedelta(days=days)
    except ValueError:
        pass

    # Try parsing as date
    try:
        return date.fromisoformat(input_str)
    except ValueError:
        pass

    # Default
    return date.today() + timedelta(days=default_days)


def format_follow_up_date(follow_up_date: date) -> str:
    """Format a follow-up date for display."""
    today = date.today()
    delta = (follow_up_date - today).days

    if delta < 0:
        return f"{follow_up_date.strftime('%b %d')} (OVERDUE by {-delta} days)"
    elif delta == 0:
        return "Today"
    elif delta == 1:
        return "Tomorrow"
    elif delta < 7:
        return f"{follow_up_date.strftime('%A')} ({delta} days)"
    else:
        return f"{follow_up_date.strftime('%b %d, %Y')} ({delta} days)"
