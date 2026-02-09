"""Repository pattern for database operations."""

from datetime import datetime, date
from pathlib import Path
from typing import Optional, List, Tuple, Dict
import json

from .connection import DatabaseConnection
from .models import (
    Lead, LeadStatus, Interaction, InteractionType,
    TemplateVariant, VariantStatus, Photo, Demo, DemoStatus,
    EnrichedData, BusinessType, ImportResult,
    VariantGenerationJob, GenerationStatus, BusinessTypeSetupStatus
)


class LeadRepository:
    """Repository for lead operations."""

    def __init__(self, db: DatabaseConnection, business_type: str, sort_ascending: bool = False):
        self.db = db
        self.business_type = business_type
        self.table = f"leads_{business_type}"
        self.interactions_table = f"interactions_{business_type}"
        self.sort_ascending = sort_ascending  # False = highest first (default), True = lowest first
        self._run_migrations()

    def _run_migrations(self):
        """Ensure all columns exist for older databases."""
        migrations = [
            ("ignore_count", "INTEGER DEFAULT 0"),
            ("ignore_history", "TEXT"),
            ("import_batch_id", "TEXT"),
            ("is_enriched", "INTEGER DEFAULT 0"),
            ("enriched_at", "TIMESTAMP"),
            ("demo_id", "INTEGER"),
            ("demo_url", "TEXT"),
            ("scrape_claimed_at", "TIMESTAMP"),  # For preventing duplicate scrapes
            ("is_active", "INTEGER DEFAULT 1"),  # For filtering leads
            ("business_type_checked", "INTEGER DEFAULT 0"),  # For business type verification
        ]
        for column, col_type in migrations:
            try:
                self.db.execute(f"ALTER TABLE {self.table} ADD COLUMN {column} {col_type}")
                self.db.commit()
            except:
                pass  # Column already exists

    def get_by_id(self, lead_id: int) -> Optional[Lead]:
        """Get lead by ID."""
        row = self.db.fetchone(f"SELECT * FROM {self.table} WHERE id = ?", (lead_id,))
        return Lead.from_row(row) if row else None

    def get_next_pending(self) -> Optional[Lead]:
        """Get the next lead to contact: new leads first, then ignored (by count)."""
        priority_order = "ASC" if self.sort_ascending else "DESC"
        # First try to get a 'new' lead
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE status = 'new' AND is_active = 1
            ORDER BY priority_score {priority_order}
            LIMIT 1
        """)
        if row:
            return Lead.from_row(row)

        # Then try 'ignored' leads, ordered by ignore_count (least ignored first)
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE status = 'ignored' AND is_active = 1
            ORDER BY ignore_count ASC, priority_score {priority_order}
            LIMIT 1
        """)
        return Lead.from_row(row) if row else None

    def get_all_pending(self, limit: int = None, offset: int = 0) -> List[Lead]:
        """Get all contactable leads: new first, then ignored."""
        priority_order = "ASC" if self.sort_ascending else "DESC"
        query = f"""
            SELECT * FROM {self.table}
            WHERE status IN ('new', 'ignored') AND is_active = 1
            ORDER BY
                CASE WHEN status = 'new' THEN 0 ELSE 1 END,
                ignore_count ASC,
                priority_score {priority_order}
        """

        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            rows = self.db.fetchall(query, (limit, offset))
        else:
            rows = self.db.fetchall(query)

        return [Lead.from_row(row) for row in rows]

    def get_pending_without_demos(self, buffer_size: int = 10) -> List[Lead]:
        """
        Get leads from the top of the queue that need demos.
        Only returns leads within the top `buffer_size` of the pending queue.
        """
        priority_order = "ASC" if self.sort_ascending else "DESC"
        # Use subquery to get only leads in top N that need demos
        rows = self.db.fetchall(f"""
            SELECT * FROM (
                SELECT * FROM {self.table}
                WHERE status IN ('new', 'ignored') AND is_active = 1
                ORDER BY
                    CASE WHEN status = 'new' THEN 0 ELSE 1 END,
                    ignore_count ASC,
                    priority_score {priority_order}
                LIMIT ?
            ) AS top_leads
            WHERE demo_id IS NULL OR demo_url IS NULL
        """, (buffer_size,))

        return [Lead.from_row(row) for row in rows]

    def get_by_status(self, status: LeadStatus, limit: int = 100) -> List[Lead]:
        """Get leads by status."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE status = ?
            ORDER BY updated_at DESC
            LIMIT ?
        """, (status.value, limit))
        return [Lead.from_row(row) for row in rows]

    def get_follow_ups_due(self, as_of: date = None) -> List[Lead]:
        """Get leads with follow-up dates due or overdue."""
        if as_of is None:
            as_of = date.today()
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE status = 'follow_up' AND follow_up_date <= ?
            ORDER BY follow_up_date ASC
        """, (as_of.isoformat(),))
        return [Lead.from_row(row) for row in rows]

    def get_follow_ups_upcoming(self, days_ahead: int = 7) -> List[Lead]:
        """Get upcoming follow-ups within specified days."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE status = 'follow_up'
            AND follow_up_date > date('now')
            AND follow_up_date <= date('now', '+{days_ahead} days')
            ORDER BY follow_up_date ASC
        """)
        return [Lead.from_row(row) for row in rows]

    def get_all_follow_ups(self, limit: int = 100) -> List[Lead]:
        """Get all follow-up leads ordered by when they were added."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE status = 'follow_up'
            ORDER BY status_updated_at ASC
            LIMIT ?
        """, (limit,))
        return [Lead.from_row(row) for row in rows]

    def reset_all_follow_ups_to_new(self) -> int:
        """Move all follow-up leads back to new status. Returns count of affected leads."""
        cursor = self.db.execute(f"""
            UPDATE {self.table}
            SET status = 'new', follow_up_date = NULL, follow_up_notes = NULL
            WHERE status = 'follow_up'
        """)
        self.db.commit()
        return cursor.rowcount

    def mark_as_new(self, lead_id: int) -> bool:
        """Move a lead back to new status."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET status = 'new', follow_up_date = NULL, follow_up_notes = NULL
            WHERE id = ?
        """, (lead_id,))
        self.db.commit()
        return True

    def count_by_status(self) -> dict:
        """Get count of qualified (active) leads by status."""
        rows = self.db.fetchall(f"""
            SELECT status, COUNT(*) as count
            FROM {self.table}
            WHERE is_active = 1
            GROUP BY status
        """)
        return {row['status']: row['count'] for row in rows}

    def count_total(self) -> int:
        """Get total lead count."""
        result = self.db.fetchone(f"SELECT COUNT(*) as count FROM {self.table}")
        return result['count'] if result else 0

    def count_unenriched(self) -> int:
        """Get count of leads not yet enriched."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE is_enriched = 0
        """)
        return result['count'] if result else 0

    def count_active(self) -> int:
        """Get count of active leads."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE is_active = 1
        """)
        return result['count'] if result else 0

    def count_inactive(self) -> int:
        """Get count of inactive leads."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE is_active = 0
        """)
        return result['count'] if result else 0

    def get_review_count_range(self) -> Tuple[int, int]:
        """Get min and max review counts across all leads."""
        result = self.db.fetchone(f"""
            SELECT MIN(review_count) as min_reviews, MAX(review_count) as max_reviews
            FROM {self.table}
        """)
        if result:
            return (result['min_reviews'] or 0, result['max_reviews'] or 0)
        return (0, 0)

    def get_rating_range(self) -> Tuple[float, float]:
        """Get min and max ratings across all leads."""
        result = self.db.fetchone(f"""
            SELECT MIN(rating) as min_rating, MAX(rating) as max_rating
            FROM {self.table}
            WHERE rating IS NOT NULL
        """)
        if result:
            return (result['min_rating'] or 0.0, result['max_rating'] or 5.0)
        return (0.0, 5.0)

    def deactivate_by_review_count(self, min_reviews: int, max_reviews: int) -> int:
        """Deactivate leads outside the review count range. Returns count affected."""
        cursor = self.db.execute(f"""
            UPDATE {self.table}
            SET is_active = 0, updated_at = ?
            WHERE (review_count < ? OR review_count > ?) AND is_active = 1
        """, (datetime.now().isoformat(), min_reviews, max_reviews))
        self.db.commit()
        return cursor.rowcount

    def deactivate_by_rating(self, min_rating: float, max_rating: float) -> int:
        """Deactivate leads outside the rating range. Returns count affected."""
        cursor = self.db.execute(f"""
            UPDATE {self.table}
            SET is_active = 0, updated_at = ?
            WHERE (rating IS NULL OR rating < ? OR rating > ?) AND is_active = 1
        """, (datetime.now().isoformat(), min_rating, max_rating))
        self.db.commit()
        return cursor.rowcount

    def reactivate_all(self) -> int:
        """Reactivate all inactive leads. Returns count affected."""
        cursor = self.db.execute(f"""
            UPDATE {self.table}
            SET is_active = 1, updated_at = ?
            WHERE is_active = 0
        """, (datetime.now().isoformat(),))
        self.db.commit()
        return cursor.rowcount

    def apply_qualification_filters(
        self,
        min_reviews: int | None,
        max_reviews: int | None,
        min_rating: float | None,
        max_rating: float | None,
    ) -> tuple[int, int]:
        """
        Apply qualification filters considering both review count and rating together.
        Returns (deactivated_count, reactivated_count).
        """
        now = datetime.now().isoformat()

        # Build conditions for what qualifies
        qualify_conditions = []
        params_qualify = []

        if min_reviews is not None:
            qualify_conditions.append("review_count >= ?")
            params_qualify.append(min_reviews)
        if max_reviews is not None:
            qualify_conditions.append("review_count <= ?")
            params_qualify.append(max_reviews)
        if min_rating is not None:
            qualify_conditions.append("(rating IS NOT NULL AND rating >= ?)")
            params_qualify.append(min_rating)
        if max_rating is not None:
            qualify_conditions.append("(rating IS NULL OR rating <= ?)")
            params_qualify.append(max_rating)

        # If no filters, nothing to do
        if not qualify_conditions:
            return (0, 0)

        qualify_where = " AND ".join(qualify_conditions)

        # Reactivate leads that pass ALL filters
        cursor = self.db.execute(f"""
            UPDATE {self.table}
            SET is_active = 1, updated_at = ?
            WHERE {qualify_where} AND is_active = 0
        """, (now, *params_qualify))
        reactivated = cursor.rowcount

        # Deactivate leads that fail ANY filter
        cursor = self.db.execute(f"""
            UPDATE {self.table}
            SET is_active = 0, updated_at = ?
            WHERE NOT ({qualify_where}) AND is_active = 1
        """, (now, *params_qualify))
        deactivated = cursor.rowcount

        self.db.commit()
        return (deactivated, reactivated)

    def set_active(self, lead_id: int, is_active: bool) -> None:
        """Set the active status of a lead."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET is_active = ?, updated_at = ?
            WHERE id = ?
        """, (1 if is_active else 0, datetime.now().isoformat(), lead_id))
        self.db.commit()

    def mark_website_checked(self, lead_id: int) -> None:
        """Mark a lead as having been through the website check."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET website_checked = 1, updated_at = ?
            WHERE id = ?
        """, (datetime.now().isoformat(), lead_id))
        self.db.commit()

    def get_website_check_breakdown(self) -> tuple[int, int]:
        """Get breakdown of already-scanned leads: (no_website, has_website).

        no_website = website_checked AND still active (passed check)
        has_website = website_checked AND inactive (disqualified by website)
        """
        row = self.db.fetchone(f"""
            SELECT
                COALESCE(SUM(CASE WHEN website_checked = 1 AND is_active = 1 THEN 1 ELSE 0 END), 0) AS no_website,
                COALESCE(SUM(CASE WHEN website_checked = 1 AND is_active = 0 THEN 1 ELSE 0 END), 0) AS has_website
            FROM {self.table}
            WHERE status IN ('new', 'ignored')
        """)
        return (row['no_website'], row['has_website'])

    def reset_website_checked(self) -> int:
        """Clear website_checked flag on all leads. Returns count affected."""
        cursor = self.db.execute(f"""
            UPDATE {self.table}
            SET website_checked = 0, updated_at = ?
            WHERE website_checked = 1
        """, (datetime.now().isoformat(),))
        self.db.commit()
        return cursor.rowcount

    def mark_business_type_checked(self, lead_id: int) -> None:
        """Mark a lead as having been through the business type check."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET business_type_checked = 1, updated_at = ?
            WHERE id = ?
        """, (datetime.now().isoformat(), lead_id))
        self.db.commit()

    def get_business_type_check_breakdown(self) -> tuple[int, int]:
        """Get breakdown of already-scanned leads: (correct_type, wrong_type).

        correct_type = business_type_checked AND still active (passed check)
        wrong_type = business_type_checked AND inactive (disqualified by type)
        """
        row = self.db.fetchone(f"""
            SELECT
                COALESCE(SUM(CASE WHEN business_type_checked = 1 AND is_active = 1 THEN 1 ELSE 0 END), 0) AS correct_type,
                COALESCE(SUM(CASE WHEN business_type_checked = 1 AND is_active = 0 THEN 1 ELSE 0 END), 0) AS wrong_type
            FROM {self.table}
            WHERE status IN ('new', 'ignored')
        """)
        return (row['correct_type'], row['wrong_type'])

    def reset_business_type_checked(self) -> int:
        """Clear business_type_checked flag on all leads. Returns count affected."""
        cursor = self.db.execute(f"""
            UPDATE {self.table}
            SET business_type_checked = 0, updated_at = ?
            WHERE business_type_checked = 1
        """, (datetime.now().isoformat(),))
        self.db.commit()
        return cursor.rowcount

    def update_status(
        self,
        lead_id: int,
        status: LeadStatus,
        notes: Optional[str] = None
    ) -> None:
        """Update lead status and log interaction."""
        lead = self.get_by_id(lead_id)
        if not lead:
            return

        old_status = lead.status.value
        now = datetime.now().isoformat()

        with self.db.transaction() as conn:
            conn.execute(f"""
                UPDATE {self.table}
                SET status = ?, status_updated_at = ?, updated_at = ?
                WHERE id = ?
            """, (status.value, now, now, lead_id))

            # Log interaction
            conn.execute(f"""
                INSERT INTO {self.interactions_table}
                (lead_id, interaction_type, old_value, new_value, notes)
                VALUES (?, 'status_change', ?, ?, ?)
            """, (lead_id, old_status, status.value, notes))

    def update_demo(self, lead_id: int, demo_id: int, demo_url: str) -> None:
        """Update lead with demo information."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET demo_id = ?, demo_url = ?, updated_at = ?
            WHERE id = ?
        """, (demo_id, demo_url, datetime.now().isoformat(), lead_id))
        self.db.commit()

    def mark_enriched(self, lead_id: int) -> None:
        """Mark lead as enriched and release any scrape claim."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET is_enriched = 1, enriched_at = ?, updated_at = ?, scrape_claimed_at = NULL
            WHERE id = ?
        """, (datetime.now().isoformat(), datetime.now().isoformat(), lead_id))

    def claim_for_scrape(self, lead_id: int, stale_minutes: int = 5) -> bool:
        """
        Atomically claim a lead for scraping. Prevents duplicate scrapes.

        Returns True if claim successful, False if already claimed by another worker.
        A claim is considered stale after `stale_minutes` and can be reclaimed.
        """
        now = datetime.now()
        stale_threshold = (now - __import__('datetime').timedelta(minutes=stale_minutes)).isoformat()

        # Try to claim: only succeeds if not claimed or claim is stale
        result = self.db.execute(f"""
            UPDATE {self.table}
            SET scrape_claimed_at = ?
            WHERE id = ?
            AND (scrape_claimed_at IS NULL OR scrape_claimed_at < ?)
        """, (now.isoformat(), lead_id, stale_threshold))
        self.db.commit()

        return result.rowcount > 0

    def release_scrape_claim(self, lead_id: int) -> None:
        """Release a scrape claim on a lead."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET scrape_claimed_at = NULL
            WHERE id = ?
        """, (lead_id,))
        self.db.commit()

    def update_payment_link(self, lead_id: int, payment_link: str) -> None:
        """Update lead with standard Stripe payment link."""
        self.update_payment_links(lead_id, standard_link=payment_link)

    def update_payment_links(
        self,
        lead_id: int,
        standard_link: Optional[str] = None,
        discount_link: Optional[str] = None
    ) -> None:
        """Update lead with Stripe payment links."""
        updates = []
        params = []

        if standard_link is not None:
            updates.append("stripe_payment_link = ?")
            params.append(standard_link)

        if discount_link is not None:
            updates.append("stripe_payment_link_discount = ?")
            params.append(discount_link)

        if not updates:
            return

        updates.append("updated_at = ?")
        params.append(datetime.now().isoformat())
        params.append(lead_id)

        self.db.execute(f"""
            UPDATE {self.table}
            SET {', '.join(updates)}
            WHERE id = ?
        """, tuple(params))
        self.db.commit()

    def update_payment_status(
        self,
        lead_id: int,
        customer_id: Optional[str] = None,
        subscription_id: Optional[str] = None,
        setup_fee_paid: Optional[bool] = None,
        subscription_status: Optional[str] = None,
        last_payment_failed: Optional[bool] = None
    ) -> None:
        """Update payment status fields for a lead."""
        updates = []
        params = []

        if customer_id is not None:
            updates.append("stripe_customer_id = ?")
            params.append(customer_id)

        if subscription_id is not None:
            updates.append("stripe_subscription_id = ?")
            params.append(subscription_id)

        if setup_fee_paid is not None:
            updates.append("setup_fee_paid = ?")
            params.append(1 if setup_fee_paid else 0)
            if setup_fee_paid:
                updates.append("setup_fee_paid_at = ?")
                params.append(datetime.now().isoformat())

        if subscription_status is not None:
            updates.append("subscription_status = ?")
            params.append(subscription_status)
            if subscription_status == "active" and "subscription_start_date" not in updates:
                updates.append("subscription_start_date = ?")
                params.append(datetime.now().isoformat())

        if last_payment_failed is not None:
            updates.append("last_payment_failed = ?")
            params.append(1 if last_payment_failed else 0)

        if not updates:
            return

        updates.append("updated_at = ?")
        params.append(datetime.now().isoformat())

        params.append(lead_id)

        query = f"""
            UPDATE {self.table}
            SET {', '.join(updates)}
            WHERE id = ?
        """

        self.db.execute(query, tuple(params))
        self.db.commit()

    def update_last_payment_date(self, lead_id: int) -> None:
        """Update the last successful payment date."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET last_payment_date = ?, last_payment_failed = 0, updated_at = ?
            WHERE id = ?
        """, (datetime.now().isoformat(), datetime.now().isoformat(), lead_id))
        self.db.commit()

    def mark_deployed(self, lead_id: int) -> None:
        """Mark a sold lead as deployed."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET deployed = 1, deployed_at = ?, updated_at = ?
            WHERE id = ?
        """, (datetime.now().isoformat(), datetime.now().isoformat(), lead_id))
        self.db.commit()

    def get_sold_action_required(self) -> List[Lead]:
        """Get sold leads that need setup (not deployed yet)."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE status = 'sold' AND deployed = 0
            ORDER BY updated_at DESC
        """)
        return [Lead.from_row(row) for row in rows]

    def get_sold_completed(self) -> List[Lead]:
        """Get sold leads that have been deployed."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE status = 'sold' AND deployed = 1
            ORDER BY deployed_at DESC
        """)
        return [Lead.from_row(row) for row in rows]

    def get_leads_with_payments(self) -> List[Lead]:
        """Get all leads that have payment information."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE stripe_payment_link IS NOT NULL OR stripe_payment_link_discount IS NOT NULL
            ORDER BY created_at DESC
        """)
        return [Lead.from_row(row) for row in rows]

    def get_lead_by_payment_link(self, payment_link: str) -> Optional[Lead]:
        """Get lead by Stripe payment link URL."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE stripe_payment_link = ? OR stripe_payment_link_discount = ?
        """, (payment_link, payment_link))
        return Lead.from_row(row) if row else None

    def get_lead_by_customer_id(self, customer_id: str) -> Optional[Lead]:
        """Get lead by Stripe customer ID."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE stripe_customer_id = ?
        """, (customer_id,))
        return Lead.from_row(row) if row else None

    def get_lead_by_subscription_id(self, subscription_id: str) -> Optional[Lead]:
        """Get lead by Stripe subscription ID."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE stripe_subscription_id = ?
        """, (subscription_id,))
        return Lead.from_row(row) if row else None

    def move_to_queue_position(self, lead_id: int, queue_position: int = 1) -> None:
        """Move a lead to a specific queue position by adjusting priority_score.
        Queue position 1 = overall position 11 (first after buffer of 10).
        """
        target_position = 10 + queue_position  # queue pos 1 = position 11

        # Get leads ordered by priority to find the score we need
        rows = self.db.fetchall(f"""
            SELECT id, priority_score FROM {self.table}
            WHERE status IN ('new', 'ignored')
            ORDER BY
                CASE WHEN status = 'new' THEN 0 ELSE 1 END,
                ignore_count ASC,
                priority_score DESC
            LIMIT ?
        """, (target_position + 1,))

        if len(rows) >= target_position:
            # Get score of lead at target position and the one before it
            score_before = rows[target_position - 2]['priority_score'] if target_position >= 2 else 9999
            score_at = rows[target_position - 1]['priority_score']
            # Set new score between them
            new_score = (score_before + score_at) / 2
        else:
            # Not enough leads, just use a high score
            new_score = 9999

        self.db.execute(f"""
            UPDATE {self.table} SET priority_score = ?, updated_at = ? WHERE id = ?
        """, (new_score, datetime.now().isoformat(), lead_id))
        self.db.commit()

    def mark_ignored(self, lead_id: int, notes: Optional[str] = None) -> Tuple[int, bool]:
        """
        Mark lead as ignored, incrementing ignore count and tracking history.
        Returns (new_ignore_count, was_auto_rejected).
        """
        lead = self.get_by_id(lead_id)
        if not lead:
            return (0, False)

        now = datetime.now()
        new_count = lead.ignore_count + 1

        # Add to ignore history (include reason if provided)
        history = lead.ignore_history.copy()
        entry = now.strftime("%Y-%m-%d %H:%M")
        if notes:
            entry += f" - {notes}"
        history.append(entry)
        history_json = json.dumps(history)

        old_status = lead.status.value

        with self.db.transaction() as conn:
            conn.execute(f"""
                UPDATE {self.table}
                SET status = 'ignored',
                    ignore_count = ?,
                    ignore_history = ?,
                    status_updated_at = ?,
                    updated_at = ?,
                    scrape_claimed_at = NULL
                WHERE id = ?
            """, (new_count, history_json, now.isoformat(), now.isoformat(), lead_id))

            # Log interaction
            conn.execute(f"""
                INSERT INTO {self.interactions_table}
                (lead_id, interaction_type, old_value, new_value, notes)
                VALUES (?, 'status_change', ?, 'ignored', ?)
            """, (lead_id, old_status, notes))

        return (new_count, False)

    def auto_reject(self, lead_id: int, notes: Optional[str] = None) -> None:
        """Auto-reject a lead."""
        now = datetime.now()
        reject_notes = notes or "Auto-rejected after too many ignores"

        # Get current status for accurate interaction log
        lead = self.db.fetchone(f"SELECT status FROM {self.table} WHERE id = ?", (lead_id,))
        old_status = lead['status'] if lead else 'unknown'

        with self.db.transaction() as conn:
            conn.execute(f"""
                UPDATE {self.table}
                SET status = 'rejected',
                    status_updated_at = ?,
                    updated_at = ?
                WHERE id = ?
            """, (now.isoformat(), now.isoformat(), lead_id))

            conn.execute(f"""
                INSERT INTO {self.interactions_table}
                (lead_id, interaction_type, old_value, new_value, notes)
                VALUES (?, 'status_change', ?, 'rejected', ?)
            """, (lead_id, old_status, reject_notes))
        self.db.commit()

    def create(self, lead: Lead) -> int:
        """Create a new lead and return its ID."""
        cursor = self.db.execute(f"""
            INSERT INTO {self.table}
            (city, business_name, rating, review_count, address, phone,
             google_maps_url, priority_score, import_batch_id, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'new')
        """, (
            lead.city, lead.business_name, lead.rating, lead.review_count,
            lead.address, lead.phone, lead.google_maps_url, lead.priority_score,
            lead.import_batch_id
        ))
        self.db.commit()
        return cursor.lastrowid

    def bulk_import(self, leads: List[Lead], batch_id: str) -> ImportResult:
        """Bulk import leads with deduplication.

        Handles two types of duplicates:
        1. Same business_name + city (UNIQUE constraint)
        2. Same business_name + phone in different cities (cross-city duplicate)

        For cross-city duplicates, keeps the lead in the higher population city.
        """
        result = ImportResult(total_rows=len(leads), batch_id=batch_id)
        city_rankings = self._load_city_rankings()

        for lead in leads:
            lead.import_batch_id = batch_id

            # Check for cross-city duplicate (same business_name + phone, different city)
            if lead.phone:
                existing = self._find_by_name_and_phone(lead.business_name, lead.phone)
                if existing and existing.city != lead.city:
                    # Duplicate found - compare city populations
                    existing_rank = city_rankings.get(existing.city.lower(), float('inf'))
                    new_rank = city_rankings.get(lead.city.lower(), float('inf'))

                    if new_rank < existing_rank:
                        # New city is higher population - delete existing, insert new
                        self._delete_by_id(existing.id)
                    else:
                        # Existing city is higher population (or equal) - skip new lead
                        result.duplicates_skipped += 1
                        continue

            try:
                self.create(lead)
                result.imported += 1
            except Exception as e:
                if "UNIQUE constraint failed" in str(e):
                    result.duplicates_skipped += 1
                else:
                    result.errors.append(f"{lead.business_name}: {e}")

        return result

    def _load_city_rankings(self) -> Dict[str, int]:
        """Load city population rankings from us_cities.txt.

        Returns dict mapping city name (lowercase) to rank (1 = highest population).
        """
        rankings = {}
        cities_file = Path(__file__).parent.parent.parent / 'data' / 'us_cities.txt'

        if not cities_file.exists():
            return rankings

        try:
            with open(cities_file, 'r', encoding='utf-8') as f:
                for rank, line in enumerate(f, start=1):
                    line = line.strip()
                    if line:
                        # Format: "New York, NY" - extract city name before comma
                        city_name = line.split(',')[0].strip().lower()
                        if city_name and city_name not in rankings:
                            rankings[city_name] = rank
        except Exception:
            pass

        return rankings

    def _normalize_phone(self, phone: str) -> str:
        """Normalize phone number by keeping only digits (last 10 for US numbers)."""
        if not phone:
            return ""
        digits = ''.join(c for c in phone if c.isdigit())
        # For US numbers, take last 10 digits (ignore country code)
        if len(digits) >= 10:
            return digits[-10:]
        return digits

    def _find_by_name_and_phone(self, business_name: str, phone: str) -> Optional[Lead]:
        """Find a lead by business name and normalized phone number."""
        normalized = self._normalize_phone(phone)
        if len(normalized) < 10:
            return None  # Invalid phone, skip duplicate check

        # Get all leads with same business name, then check phone
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE business_name = ?
        """, (business_name,))

        for row in rows:
            lead = Lead.from_row(row)
            if lead.phone and self._normalize_phone(lead.phone) == normalized:
                return lead
        return None

    def _delete_by_id(self, lead_id: int) -> None:
        """Delete a lead by ID."""
        self.db.execute(f"DELETE FROM {self.table} WHERE id = ?", (lead_id,))
        self.db.commit()

    def get_interactions(self, lead_id: int) -> List[Interaction]:
        """Get all interactions for a lead."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.interactions_table}
            WHERE lead_id = ?
            ORDER BY created_at DESC
        """, (lead_id,))
        return [Interaction.from_row(row) for row in rows]

    def add_interaction(
        self,
        lead_id: int,
        interaction_type: InteractionType,
        notes: str = None,
        old_value: str = None,
        new_value: str = None
    ) -> None:
        """Add an interaction record."""
        self.db.execute(f"""
            INSERT INTO {self.interactions_table}
            (lead_id, interaction_type, old_value, new_value, notes)
            VALUES (?, ?, ?, ?, ?)
        """, (lead_id, interaction_type.value, old_value, new_value, notes))
        self.db.commit()

    def search(self, query: str, limit: int = 50) -> List[Lead]:
        """Search leads by business name or city."""
        pattern = f"%{query}%"
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE business_name LIKE ? OR city LIKE ?
            ORDER BY priority_score DESC
            LIMIT ?
        """, (pattern, pattern, limit))
        return [Lead.from_row(row) for row in rows]

    def export_by_status(self, status: LeadStatus) -> List[Lead]:
        """Export all leads with a given status."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE status = ?
            ORDER BY business_name
        """, (status.value,))
        return [Lead.from_row(row) for row in rows]

    def delete_all(self) -> int:
        """Delete all leads and return count deleted."""
        # Get count first
        count = self.count_total()
        # Delete all interactions
        self.db.execute(f"DELETE FROM {self.interactions_table}")
        # Delete all leads
        self.db.execute(f"DELETE FROM {self.table}")
        self.db.commit()
        return count


class TemplateVariantRepository:
    """Repository for template variant operations."""

    def __init__(self, db: DatabaseConnection, business_type: str):
        self.db = db
        self.business_type = business_type
        self.table = f"template_variants_{business_type}"
        self._run_migrations()

    def _run_migrations(self):
        """Ensure all columns exist for older databases."""
        migrations = [
            ("status", "TEXT DEFAULT 'available'"),
            ("assigned_demo_id", "INTEGER"),
            ("retired_at", "TIMESTAMP"),
        ]
        for column, col_type in migrations:
            try:
                self.db.execute(f"ALTER TABLE {self.table} ADD COLUMN {column} {col_type}")
                self.db.commit()
            except:
                pass  # Column already exists

    def get_all(self) -> List[TemplateVariant]:
        """Get all template variants."""
        rows = self.db.fetchall(f"SELECT * FROM {self.table} ORDER BY variant_name")
        return [TemplateVariant.from_row(row) for row in rows]

    def get_available(self) -> List[TemplateVariant]:
        """Get available template variants."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE status = 'available'
            ORDER BY times_used ASC, last_used_at ASC NULLS FIRST
        """)
        return [TemplateVariant.from_row(row) for row in rows]

    def get_least_used(self) -> Optional[TemplateVariant]:
        """Get the least recently used available variant."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE status = 'available'
            ORDER BY last_used_at ASC NULLS FIRST, times_used ASC
            LIMIT 1
        """)
        return TemplateVariant.from_row(row) if row else None

    def get_by_id(self, variant_id: int) -> Optional[TemplateVariant]:
        """Get variant by ID."""
        row = self.db.fetchone(f"SELECT * FROM {self.table} WHERE id = ?", (variant_id,))
        return TemplateVariant.from_row(row) if row else None

    def get_by_name(self, variant_name: str) -> Optional[TemplateVariant]:
        """Get variant by name."""
        row = self.db.fetchone(f"SELECT * FROM {self.table} WHERE variant_name = ?", (variant_name,))
        return TemplateVariant.from_row(row) if row else None

    def delete(self, variant_id: int) -> None:
        """Delete a variant by ID."""
        self.db.execute(f"DELETE FROM {self.table} WHERE id = ?", (variant_id,))
        self.db.commit()

    def create(self, variant: TemplateVariant) -> int:
        """
        Create a new template variant, or return existing ID if already exists.

        This is idempotent - safe to call multiple times for the same variant.
        """
        # Check if variant already exists
        existing = self.db.fetchone(
            f"SELECT id FROM {self.table} WHERE variant_name = ?",
            (variant.variant_name,)
        )
        if existing:
            return existing['id']

        color_scheme_json = json.dumps(variant.color_scheme) if variant.color_scheme else None
        status = variant.status.value if isinstance(variant.status, VariantStatus) else variant.status
        try:
            cursor = self.db.execute(f"""
                INSERT INTO {self.table}
                (variant_name, folder_path, style_description, color_scheme, status)
                VALUES (?, ?, ?, ?, ?)
            """, (variant.variant_name, variant.folder_path, variant.style_description, color_scheme_json, status))
            self.db.commit()
            return cursor.lastrowid
        except Exception as e:
            # Handle race condition - another thread may have inserted
            if "UNIQUE constraint failed" in str(e):
                existing = self.db.fetchone(
                    f"SELECT id FROM {self.table} WHERE variant_name = ?",
                    (variant.variant_name,)
                )
                if existing:
                    return existing['id']
            raise

    def mark_used(self, variant_id: int) -> None:
        """Mark a variant as used (increment counter, update timestamp)."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET times_used = times_used + 1, last_used_at = ?
            WHERE id = ?
        """, (datetime.now().isoformat(), variant_id))
        self.db.commit()

    def acquire_for_demo(self, demo_id: Optional[int] = None) -> Optional[TemplateVariant]:
        """
        Atomically acquire an available variant for a demo.
        Returns the variant if successful, None if no variants available.
        """
        with self.db.transaction() as conn:
            # Get least used available variant
            row = conn.execute(f"""
                SELECT * FROM {self.table}
                WHERE status = 'available'
                ORDER BY last_used_at ASC NULLS FIRST, times_used ASC
                LIMIT 1
            """).fetchone()

            if not row:
                return None

            variant = TemplateVariant.from_row(dict(row))

            # Mark as in_use
            conn.execute(f"""
                UPDATE {self.table}
                SET status = 'in_use',
                    assigned_demo_id = ?,
                    times_used = times_used + 1,
                    last_used_at = ?
                WHERE id = ?
            """, (demo_id, datetime.now().isoformat(), variant.id))

        variant.status = VariantStatus.IN_USE
        variant.assigned_demo_id = demo_id
        return variant

    def retire_variant(self, variant_id: int) -> bool:
        """Mark a variant as retired (sold). Returns True if successful."""
        result = self.db.execute(f"""
            UPDATE {self.table}
            SET status = 'retired', retired_at = ?
            WHERE id = ? AND status = 'in_use'
        """, (datetime.now().isoformat(), variant_id))
        self.db.commit()
        return result.rowcount > 0

    def return_to_pool(self, variant_id: int) -> bool:
        """Return a variant to the available pool. Returns True if successful."""
        result = self.db.execute(f"""
            UPDATE {self.table}
            SET status = 'available', assigned_demo_id = NULL
            WHERE id = ? AND status = 'in_use'
        """, (variant_id,))
        self.db.commit()
        return result.rowcount > 0

    def count(self) -> int:
        """Get total count of variants."""
        result = self.db.fetchone(f"SELECT COUNT(*) as count FROM {self.table}")
        return result['count'] if result else 0

    def count_available(self) -> int:
        """Get count of available variants."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE status = 'available'
        """)
        return result['count'] if result else 0

    def count_by_status(self) -> dict:
        """Get count of variants by status."""
        rows = self.db.fetchall(f"""
            SELECT status, COUNT(*) as count
            FROM {self.table}
            GROUP BY status
        """)
        return {row['status']: row['count'] for row in rows}

    def delete_all(self) -> int:
        """Delete all variants and return count deleted."""
        result = self.db.fetchone(f"SELECT COUNT(*) as count FROM {self.table}")
        count = result['count'] if result else 0
        self.db.execute(f"DELETE FROM {self.table}")
        self.db.commit()
        return count

    def get_active(self) -> Optional[TemplateVariant]:
        """Get the active variant (queue_position=1)."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE queue_position = 1
            LIMIT 1
        """)
        return TemplateVariant.from_row(row) if row else None

    def get_next(self) -> Optional[TemplateVariant]:
        """Get the next variant in queue (queue_position=2)."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE queue_position = 2
            LIMIT 1
        """)
        return TemplateVariant.from_row(row) if row else None

    def retire_and_shift(self, variant_id: int, customer_name: str) -> bool:
        """
        Retire a variant and reassign queue positions.
        Only updates status in database - folder and paths stay unchanged.
        Returns True if successful.
        """
        # Retire the variant in database (don't touch folder_path or variant_name)
        with self.db.transaction() as conn:
            conn.execute(f"""
                UPDATE {self.table}
                SET status = 'retired',
                    retired_to_customer = ?,
                    retired_at = ?,
                    queue_position = NULL
                WHERE id = ?
            """, (customer_name, datetime.now().isoformat(), variant_id))

        # Reassign queue positions sorted by variant number
        self.reassign_queue_positions()

        return True

    def reassign_queue_positions(self) -> int:
        """
        Reassign queue positions 1-10 to available variants, sorted by variant number in name.
        Returns the number of variants assigned to queue positions.
        """
        import re

        # Clear all queue positions first
        self.db.execute(f"UPDATE {self.table} SET queue_position = NULL")

        # Get all available variants
        available = self.db.fetchall(f"""
            SELECT id, variant_name FROM {self.table}
            WHERE status = 'available'
        """)

        # Extract number from variant_name and sort
        variants_with_numbers = []
        for v in available:
            match = re.search(r'variant_(\d+)', v['variant_name'])
            if match:
                num = int(match.group(1))
                variants_with_numbers.append((num, v['id']))

        # Sort by variant number
        variants_with_numbers.sort(key=lambda x: x[0])

        # Assign queue positions to first 10
        for i, (num, variant_id) in enumerate(variants_with_numbers[:10], 1):
            self.db.execute(f"UPDATE {self.table} SET queue_position = ? WHERE id = ?", (i, variant_id))

        self.db.commit()
        return min(len(variants_with_numbers), 10)

    def sync_with_filesystem(self, templates_dir: "Path") -> dict:
        """
        Synchronize database with filesystem.

        - Registers variant folders that exist but aren't in DB
        - Removes DB entries for variants whose folders don't exist
        - Cancels queue jobs for variants that already exist
        - Resets any 'in_use' variants to 'available' (in_use is unused in current code)

        Args:
            templates_dir: Base templates directory (e.g., Path("templates"))

        Returns:
            Dict with counts: {'registered': n, 'removed': n, 'queue_cancelled': n, 'in_use_reset': n}
        """
        from pathlib import Path
        from ..agents.claude_runner import validate_template

        business_dir = templates_dir / self.business_type
        results = {'registered': 0, 'removed': 0, 'queue_cancelled': 0, 'in_use_reset': 0}

        # Reset any 'in_use' variants to 'available'
        # The 'in_use' status is a legacy artifact from old migration and is never
        # actually set by current code (demo buffer worker uses mark_used() which
        # only updates times_used/last_used_at, not status)
        reset_result = self.db.execute(f"""
            UPDATE {self.table}
            SET status = 'available'
            WHERE status = 'in_use'
        """)
        self.db.commit()
        results['in_use_reset'] = reset_result.rowcount if reset_result else 0

        if not business_dir.exists():
            return results

        # Get all variant folders on disk - categorize as complete or incomplete
        # A variant is complete only if it has both index.html AND completed.txt
        disk_variants = set()  # Complete variants
        incomplete_variants = set()  # Has index.html but no completed.txt
        for folder in business_dir.iterdir():
            # Skip _retired variants (they're preserved but not active)
            if folder.is_dir() and folder.name.startswith('variant_') and not folder.name.endswith('_retired'):
                index_file = folder / "index.html"
                completed_file = folder / "completed.txt"
                if index_file.exists() and completed_file.exists():
                    disk_variants.add(folder.name)
                elif index_file.exists() and not completed_file.exists():
                    incomplete_variants.add(folder.name)

        # Get all variants in DB
        db_variants = {v.variant_name: v for v in self.get_all()}

        # Register folders that exist on disk but not in DB
        for variant_name in disk_variants:
            if variant_name not in db_variants:
                # Validate the template first
                folder_path = business_dir / variant_name
                is_valid, errors = validate_template(folder_path)
                if is_valid:
                    variant = TemplateVariant(
                        variant_name=variant_name,
                        folder_path=f"{self.business_type}/{variant_name}",
                        status=VariantStatus.AVAILABLE,
                    )
                    self.create(variant)
                    results['registered'] += 1

        # Remove DB entries for variants that don't exist on disk
        for variant_name, variant in db_variants.items():
            if variant_name not in disk_variants:
                # Skip retired variants (they may have been sold)
                if variant.status == VariantStatus.RETIRED:
                    continue
                # Skip _retired variants (legacy bad data from before the fix)
                if variant_name.endswith('_retired'):
                    continue
                try:
                    # Clear demo references first to avoid foreign key constraint
                    demos_table = f"demos_{self.business_type}"
                    self.db.execute(f"UPDATE {demos_table} SET template_variant_id = NULL WHERE template_variant_id = ?", (variant.id,))
                    self.db.execute(f"DELETE FROM {self.table} WHERE id = ?", (variant.id,))
                    self.db.commit()
                    results['removed'] += 1
                except Exception:
                    pass  # Skip if deletion fails

        # Cancel queue jobs for variants that already exist on disk
        # (they're either already registered or we just registered them above)
        pending_jobs = self.db.fetchall("""
            SELECT id, variant_name FROM variant_generation_queue
            WHERE business_type = ? AND status IN ('pending', 'in_progress')
        """, (self.business_type,))

        for job in pending_jobs:
            if job['variant_name'] in disk_variants:
                # Variant already exists and is registered - mark job as completed
                self.db.execute("""
                    UPDATE variant_generation_queue
                    SET status = 'completed', completed_at = datetime('now')
                    WHERE id = ?
                """, (job['id'],))
                self.db.commit()
                results['queue_cancelled'] += 1

        # NOTE: Do not auto-queue incomplete variants here.
        # Incomplete variants should only be queued via the Manage Variants menu.
        results['incomplete_queued'] = 0

        return results


class DemoRepository:
    """Repository for demo operations."""

    def __init__(self, db: DatabaseConnection, business_type: str):
        self.db = db
        self.business_type = business_type
        self.table = f"demos_{business_type}"
        self._run_migrations()

    def _run_migrations(self):
        """Ensure all columns exist for older databases."""
        migrations = [
            ("synced_at", "TIMESTAMP"),
        ]
        for column, col_type in migrations:
            try:
                self.db.execute(f"ALTER TABLE {self.table} ADD COLUMN {column} {col_type}")
                self.db.commit()
            except:
                pass  # Column already exists

    def mark_all_synced(self) -> int:
        """Mark all ready/assigned demos as synced. Returns count updated."""
        now = datetime.now().isoformat()
        result = self.db.execute(f"""
            UPDATE {self.table}
            SET synced_at = ?
            WHERE status IN ('ready', 'assigned')
        """, (now,))
        self.db.commit()
        return result.rowcount

    def mark_unsynced(self, demo_id: int):
        """Clear synced_at for a specific demo."""
        self.db.execute(f"UPDATE {self.table} SET synced_at = NULL WHERE id = ?", (demo_id,))
        self.db.commit()

    def mark_all_unsynced(self):
        """Clear synced_at for all demos."""
        self.db.execute(f"UPDATE {self.table} SET synced_at = NULL WHERE synced_at IS NOT NULL")
        self.db.commit()

    def get_by_id(self, demo_id: int) -> Optional[Demo]:
        """Get demo by ID."""
        row = self.db.fetchone(f"SELECT * FROM {self.table} WHERE id = ?", (demo_id,))
        return Demo.from_row(row) if row else None

    def get_by_lead(self, lead_id: int) -> Optional[Demo]:
        """Get demo assigned to a lead."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE lead_id = ?
            ORDER BY created_at DESC
            LIMIT 1
        """, (lead_id,))
        return Demo.from_row(row) if row else None

    def get_next_buffer_item(self) -> Optional[Demo]:
        """Get next ready demo from buffer."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE is_buffer_item = 1 AND status = 'ready'
            ORDER BY buffer_position ASC
            LIMIT 1
        """)
        return Demo.from_row(row) if row else None

    def get_buffer_count(self) -> int:
        """Count ready demos in buffer."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE is_buffer_item = 1 AND status = 'ready'
        """)
        return result['count'] if result else 0

    def get_max_buffer_position(self) -> int:
        """Get the maximum buffer position."""
        result = self.db.fetchone(f"""
            SELECT MAX(buffer_position) as max_pos FROM {self.table}
            WHERE is_buffer_item = 1
        """)
        return result['max_pos'] if result and result['max_pos'] else 0

    def create(self, demo: Demo) -> int:
        """Create a new demo."""
        cursor = self.db.execute(f"""
            INSERT INTO {self.table}
            (lead_id, template_variant_id, slug, output_folder, local_url,
             public_url, status, is_buffer_item, buffer_position, demo_type)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            demo.lead_id, demo.template_variant_id, demo.slug,
            demo.output_folder, demo.local_url, demo.public_url,
            demo.status.value, int(demo.is_buffer_item), demo.buffer_position,
            demo.demo_type
        ))
        self.db.commit()
        return cursor.lastrowid

    def update_status(self, demo_id: int, status: DemoStatus) -> None:
        """Update demo status."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET status = ?
            WHERE id = ?
        """, (status.value, demo_id))
        self.db.commit()

    def assign_to_lead(self, demo_id: int, lead_id: int) -> None:
        """Assign a buffer demo to a lead."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET lead_id = ?, is_buffer_item = 0, status = 'assigned',
                assigned_at = ?
            WHERE id = ?
        """, (lead_id, datetime.now().isoformat(), demo_id))
        self.db.commit()

    def get_by_slug(self, slug: str) -> Optional[Demo]:
        """Get demo by URL slug."""
        row = self.db.fetchone(f"SELECT * FROM {self.table} WHERE slug = ?", (slug,))
        return Demo.from_row(row) if row else None

    def get_all(self) -> List[Demo]:
        """Get all demos."""
        rows = self.db.fetchall(f"SELECT * FROM {self.table}")
        return [Demo.from_row(row) for row in rows]

    def count_all(self) -> int:
        """Get total count of demos."""
        result = self.db.fetchone(f"SELECT COUNT(*) as count FROM {self.table}")
        return result['count'] if result else 0

    def delete_all(self) -> int:
        """Delete all demos and return count deleted."""
        count = self.count_all()
        self.db.execute(f"DELETE FROM {self.table}")
        self.db.commit()
        return count

    def get_primary_for_lead(self, lead_id: int) -> Optional[Demo]:
        """Get primary demo for a lead."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE lead_id = ? AND demo_type = 'primary'
            LIMIT 1
        """, (lead_id,))
        return Demo.from_row(row) if row else None

    def get_backup_for_lead(self, lead_id: int) -> Optional[Demo]:
        """Get backup demo for a lead."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE lead_id = ? AND demo_type = 'backup'
            LIMIT 1
        """, (lead_id,))
        return Demo.from_row(row) if row else None

    def promote_backup(self, lead_id: int) -> bool:
        """Promote backup demo to primary for a lead. Returns True if successful."""
        # First delete any existing primary (to avoid UNIQUE constraint violation)
        self.db.execute(f"""
            DELETE FROM {self.table}
            WHERE lead_id = ? AND demo_type = 'primary'
        """, (lead_id,))

        # Update both demo_type and slug (remove "-backup" suffix)
        result = self.db.execute(f"""
            UPDATE {self.table}
            SET demo_type = 'primary',
                slug = REPLACE(slug, '-backup', '')
            WHERE lead_id = ? AND demo_type = 'backup'
        """, (lead_id,))
        self.db.commit()
        return result.rowcount > 0

    def delete_primaries_by_variant(self, variant_id: int) -> List[int]:
        """
        Delete all primary demos using a specific variant.
        Returns list of affected lead_ids.
        """
        # First get the affected lead IDs
        rows = self.db.fetchall(f"""
            SELECT lead_id FROM {self.table}
            WHERE template_variant_id = ? AND demo_type = 'primary' AND lead_id IS NOT NULL
        """, (variant_id,))
        lead_ids = [row['lead_id'] for row in rows]

        # Delete the demos
        self.db.execute(f"""
            DELETE FROM {self.table}
            WHERE template_variant_id = ? AND demo_type = 'primary'
        """, (variant_id,))
        self.db.commit()

        return lead_ids

    def delete_all_primaries(self) -> List[int]:
        """
        Delete ALL primary demos (for variant rotation where all leads rotate together).
        Returns list of affected lead_ids.
        """
        # First get all lead IDs with primary demos
        rows = self.db.fetchall(f"""
            SELECT lead_id FROM {self.table}
            WHERE demo_type = 'primary' AND lead_id IS NOT NULL
        """)
        lead_ids = [row['lead_id'] for row in rows]

        # Delete all primary demos
        self.db.execute(f"""
            DELETE FROM {self.table}
            WHERE demo_type = 'primary'
        """)
        self.db.commit()

        return lead_ids

    def get_leads_needing_backups(self) -> List[int]:
        """Get lead IDs that have a primary demo but no backup demo."""
        rows = self.db.fetchall(f"""
            SELECT DISTINCT d1.lead_id
            FROM {self.table} d1
            WHERE d1.demo_type = 'primary'
              AND d1.lead_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM {self.table} d2
                  WHERE d2.lead_id = d1.lead_id AND d2.demo_type = 'backup'
              )
        """)
        return [row['lead_id'] for row in rows]


class DemoSlugRepository:
    """Repository for global demo slug operations (flat URL structure)."""

    def __init__(self, db: DatabaseConnection):
        self.db = db
        self.table = "demo_slugs"

    def get_all_slugs(self) -> set:
        """Get all registered slugs as a set."""
        rows = self.db.fetchall(f"SELECT slug FROM {self.table}")
        return {row['slug'] for row in rows}

    def register_slug(self, slug: str, business_type: str, lead_id: Optional[int] = None) -> bool:
        """Register a new slug. Returns True if successful, False if slug already exists."""
        try:
            self.db.execute(f"""
                INSERT INTO {self.table} (slug, business_type, lead_id)
                VALUES (?, ?, ?)
            """, (slug, business_type, lead_id))
            self.db.commit()
            return True
        except Exception as e:
            if "UNIQUE constraint failed" in str(e):
                return False
            raise

    def unregister_slug(self, slug: str) -> bool:
        """Remove a slug registration. Returns True if removed."""
        result = self.db.execute(f"DELETE FROM {self.table} WHERE slug = ?", (slug,))
        self.db.commit()
        return result.rowcount > 0

    def get_business_type(self, slug: str) -> Optional[str]:
        """Get the business type that owns a slug."""
        row = self.db.fetchone(f"SELECT business_type FROM {self.table} WHERE slug = ?", (slug,))
        return row['business_type'] if row else None

    def clear_for_business_type(self, business_type: str) -> int:
        """Clear all slugs for a business type. Returns count deleted."""
        result = self.db.fetchone(f"SELECT COUNT(*) as count FROM {self.table} WHERE business_type = ?", (business_type,))
        count = result['count'] if result else 0
        self.db.execute(f"DELETE FROM {self.table} WHERE business_type = ?", (business_type,))
        self.db.commit()
        return count

    def get_slug_info(self, slug: str) -> Optional[dict]:
        """Get full info for a slug (business_type, lead_id)."""
        row = self.db.fetchone(f"SELECT * FROM {self.table} WHERE slug = ?", (slug,))
        return dict(row) if row else None


class PhotoRepository:
    """Repository for photo operations."""

    def __init__(self, db: DatabaseConnection, business_type: str):
        self.db = db
        self.business_type = business_type
        self.table = f"photos_{business_type}"

    def get_by_lead(self, lead_id: int) -> List[Photo]:
        """Get all photos for a lead."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE lead_id = ?
            ORDER BY is_primary DESC, id ASC
        """, (lead_id,))
        return [Photo.from_row(row) for row in rows]

    def create(self, photo: Photo) -> int:
        """Create a new photo record."""
        cursor = self.db.execute(f"""
            INSERT INTO {self.table}
            (lead_id, photo_url, local_path, photo_type, is_primary)
            VALUES (?, ?, ?, ?, ?)
        """, (photo.lead_id, photo.photo_url, photo.local_path,
              photo.photo_type, int(photo.is_primary)))
        self.db.commit()
        return cursor.lastrowid

    def count_by_lead(self, lead_id: int) -> int:
        """Count photos for a lead."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE lead_id = ?
        """, (lead_id,))
        return result['count'] if result else 0

    def count_all(self) -> int:
        """Get total count of photos."""
        result = self.db.fetchone(f"SELECT COUNT(*) as count FROM {self.table}")
        return result['count'] if result else 0

    def delete_all(self) -> int:
        """Delete all photos and return count deleted."""
        count = self.count_all()
        self.db.execute(f"DELETE FROM {self.table}")
        self.db.commit()
        return count


class EnrichedDataRepository:
    """Repository for enriched data operations."""

    def __init__(self, db: DatabaseConnection, business_type: str):
        self.db = db
        self.business_type = business_type
        self.table = f"enriched_data_{business_type}"

    def get_by_lead(self, lead_id: int) -> Optional[EnrichedData]:
        """Get enriched data for a lead."""
        row = self.db.fetchone(f"SELECT * FROM {self.table} WHERE lead_id = ?", (lead_id,))
        return EnrichedData.from_row(row) if row else None

    def create_or_update(self, data: EnrichedData) -> int:
        """Create or update enriched data."""
        hours_json = json.dumps(data.hours_json) if data.hours_json else None
        categories_json = json.dumps(data.categories) if data.categories else None
        attributes_json = json.dumps(data.attributes) if data.attributes else None
        reviews_json = json.dumps(data.reviews) if data.reviews else None
        web_results_json = json.dumps(data.qualification_web_results) if data.qualification_web_results else None
        is_24_7_int = 1 if data.is_24_7 else 0

        existing = self.get_by_lead(data.lead_id)
        if existing:
            self.db.execute(f"""
                UPDATE {self.table}
                SET hours_json = ?, is_24_7 = ?, website = ?, description = ?,
                    categories = ?, attributes = ?, photo_count = ?,
                    reviews = ?, qualification_web_results = ?, scraped_at = ?
                WHERE lead_id = ?
            """, (hours_json, is_24_7_int, data.website, data.description,
                  categories_json, attributes_json, data.photo_count,
                  reviews_json, web_results_json, datetime.now().isoformat(), data.lead_id))
            self.db.commit()
            return existing.id
        else:
            cursor = self.db.execute(f"""
                INSERT INTO {self.table}
                (lead_id, hours_json, is_24_7, website, description, categories,
                 attributes, photo_count, reviews, qualification_web_results)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (data.lead_id, hours_json, is_24_7_int, data.website, data.description,
                  categories_json, attributes_json, data.photo_count, reviews_json, web_results_json))
            self.db.commit()
            return cursor.lastrowid

    def update_web_results(self, lead_id: int, web_results: list) -> None:
        """Update only the qualification_web_results for a lead.

        Creates a minimal enriched_data row if one doesn't exist yet,
        or updates the column in-place without touching other fields.
        """
        web_results_json = json.dumps(web_results) if web_results else None
        existing = self.get_by_lead(lead_id)
        if existing:
            self.db.execute(
                f"UPDATE {self.table} SET qualification_web_results = ? WHERE lead_id = ?",
                (web_results_json, lead_id),
            )
        else:
            self.db.execute(
                f"INSERT INTO {self.table} (lead_id, qualification_web_results) VALUES (?, ?)",
                (lead_id, web_results_json),
            )
        self.db.commit()

    def delete_all(self) -> int:
        """Delete all enriched data and return count deleted."""
        result = self.db.fetchone(f"SELECT COUNT(*) as count FROM {self.table}")
        count = result['count'] if result else 0
        self.db.execute(f"DELETE FROM {self.table}")
        self.db.commit()
        return count


class BusinessTypeRepository:
    """Repository for business type operations."""

    def __init__(self, db: DatabaseConnection):
        self.db = db

    def get_all(self) -> List[BusinessType]:
        """Get all active business types."""
        rows = self.db.fetchall("""
            SELECT * FROM business_types
            WHERE is_active = 1
            ORDER BY display_name
        """)
        return [BusinessType.from_row(row) for row in rows]

    def get_by_name(self, name: str) -> Optional[BusinessType]:
        """Get business type by name."""
        row = self.db.fetchone(
            "SELECT * FROM business_types WHERE name = ?",
            (name,)
        )
        return BusinessType.from_row(row) if row else None

    def create(self, bt: BusinessType) -> int:
        """Create a new business type."""
        cursor = self.db.execute("""
            INSERT INTO business_types
            (name, display_name, template_folder, demo_buffer_size, template_buffer_size)
            VALUES (?, ?, ?, ?, ?)
        """, (bt.name, bt.display_name, bt.template_folder,
              bt.demo_buffer_size, bt.template_buffer_size))
        self.db.commit()
        return cursor.lastrowid

    def get_stats(self, name: str) -> dict:
        """Get statistics for a business type. Counts only active leads for actionable stats."""
        leads_table = f"leads_{name}"

        total = self.db.fetchone(f"SELECT COUNT(*) as count FROM {leads_table}")
        inactive = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE is_active = 0"
        )
        new = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE status = 'new' AND is_active = 1"
        )
        sold = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE status = 'sold'"
        )
        ignored = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE status = 'ignored' AND is_active = 1"
        )
        follow_up = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE status = 'follow_up' AND is_active = 1"
        )
        rejected = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE status = 'rejected' AND is_active = 1"
        )

        return {
            'total': total['count'] if total else 0,
            'inactive': inactive['count'] if inactive else 0,
            'new': new['count'] if new else 0,
            'sold': sold['count'] if sold else 0,
            'ignored': ignored['count'] if ignored else 0,
            'follow_up': follow_up['count'] if follow_up else 0,
            'rejected': rejected['count'] if rejected else 0,
        }


class VariantGenerationQueueRepository:
    """Repository for variant generation queue operations."""

    def __init__(self, db: DatabaseConnection):
        self.db = db
        self.table = "variant_generation_queue"

    def reset_stale_jobs(self) -> int:
        """Reset all in_progress jobs back to pending (for app restart). Returns count reset."""
        result = self.db.execute(f"""
            UPDATE {self.table}
            SET status = 'pending', claimed_at = NULL
            WHERE status = 'in_progress'
        """)
        self.db.commit()
        return result.rowcount

    def clear_all_jobs(self) -> int:
        """Clear all pending and in_progress jobs from the queue. Returns count deleted."""
        result = self.db.execute(f"""
            DELETE FROM {self.table}
            WHERE status IN ('pending', 'in_progress')
        """)
        self.db.commit()
        return result.rowcount

    def enqueue(self, business_type: str, variant_name: str, style_index: int) -> int:
        """Add a new job to the generation queue. Returns the job ID (or existing job ID if already queued)."""
        # Check if this variant is already queued or in progress
        existing = self.db.fetchone(f"""
            SELECT id, status FROM {self.table}
            WHERE business_type = ? AND variant_name = ?
            AND status IN ('pending', 'in_progress')
        """, (business_type, variant_name))

        if existing:
            # If stuck in_progress, reset to pending so it can be picked up again
            if existing['status'] == 'in_progress':
                self.db.execute(f"""
                    UPDATE {self.table}
                    SET status = 'pending', claimed_at = NULL, attempts = 0
                    WHERE id = ?
                """, (existing['id'],))
                self.db.commit()
            return existing['id']

        # Not queued, create new job
        cursor = self.db.execute(f"""
            INSERT INTO {self.table}
            (business_type, variant_name, style_index, status)
            VALUES (?, ?, ?, 'pending')
        """, (business_type, variant_name, style_index))
        self.db.commit()
        return cursor.lastrowid

    def enqueue_batch(self, business_type: str, jobs: List[Tuple[str, int]]) -> List[int]:
        """Add multiple jobs to the queue. jobs is a list of (variant_name, style_index) tuples."""
        job_ids = []
        with self.db.transaction() as conn:
            for variant_name, style_index in jobs:
                cursor = conn.execute(f"""
                    INSERT INTO {self.table}
                    (business_type, variant_name, style_index, status)
                    VALUES (?, ?, ?, 'pending')
                """, (business_type, variant_name, style_index))
                job_ids.append(cursor.lastrowid)
        return job_ids

    def claim_job(self, business_type: Optional[str] = None) -> Optional[VariantGenerationJob]:
        """
        Atomically claim the next pending job for processing.
        Returns the job if successful, None if no jobs available.

        Args:
            business_type: If provided, only claim jobs for this business type
        """
        with self.db.transaction() as conn:
            # Get oldest pending job, optionally filtered by business type
            if business_type:
                row = conn.execute(f"""
                    SELECT * FROM {self.table}
                    WHERE status = 'pending' AND business_type = ?
                    ORDER BY created_at ASC
                    LIMIT 1
                """, (business_type,)).fetchone()
            else:
                row = conn.execute(f"""
                    SELECT * FROM {self.table}
                    WHERE status = 'pending'
                    ORDER BY created_at ASC
                    LIMIT 1
                """).fetchone()

            if not row:
                return None

            job = VariantGenerationJob.from_row(dict(row))

            # Claim it
            conn.execute(f"""
                UPDATE {self.table}
                SET status = 'in_progress',
                    claimed_at = ?,
                    attempts = attempts + 1
                WHERE id = ?
            """, (datetime.now().isoformat(), job.id))

        job.status = GenerationStatus.IN_PROGRESS
        job.attempts += 1
        return job

    def complete_job(self, job_id: int) -> bool:
        """Mark a job as completed. Returns True if successful."""
        result = self.db.execute(f"""
            UPDATE {self.table}
            SET status = 'completed', completed_at = ?
            WHERE id = ? AND status = 'in_progress'
        """, (datetime.now().isoformat(), job_id))
        self.db.commit()
        return result.rowcount > 0

    def fail_job(self, job_id: int, error_message: str, max_attempts: int = 3) -> bool:
        """
        Mark a job as failed. If under max_attempts, it becomes pending again.
        Returns True if permanently failed, False if will be retried.
        """
        job = self.get_by_id(job_id)
        if not job:
            return True

        if job.attempts >= max_attempts:
            # Permanently failed
            self.db.execute(f"""
                UPDATE {self.table}
                SET status = 'failed', error_message = ?, completed_at = ?
                WHERE id = ?
            """, (error_message, datetime.now().isoformat(), job_id))
            self.db.commit()
            return True
        else:
            # Return to pending for retry
            self.db.execute(f"""
                UPDATE {self.table}
                SET status = 'pending', error_message = ?
                WHERE id = ?
            """, (error_message, job_id))
            self.db.commit()
            return False

    def get_by_id(self, job_id: int) -> Optional[VariantGenerationJob]:
        """Get a job by ID."""
        row = self.db.fetchone(f"SELECT * FROM {self.table} WHERE id = ?", (job_id,))
        return VariantGenerationJob.from_row(row) if row else None

    def get_pending_count(self, business_type: Optional[str] = None) -> int:
        """Get count of pending jobs, optionally filtered by business type."""
        if business_type:
            result = self.db.fetchone(f"""
                SELECT COUNT(*) as count FROM {self.table}
                WHERE status = 'pending' AND business_type = ?
            """, (business_type,))
        else:
            result = self.db.fetchone(f"""
                SELECT COUNT(*) as count FROM {self.table}
                WHERE status = 'pending'
            """)
        return result['count'] if result else 0

    def get_in_progress_count(self) -> int:
        """Get count of in-progress jobs."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE status = 'in_progress'
        """)
        return result['count'] if result else 0

    def get_in_progress_count_for_type(self, business_type: str) -> int:
        """Get count of in-progress jobs for a specific business type."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE status = 'in_progress' AND business_type = ?
        """, (business_type,))
        return result['count'] if result else 0

    def get_in_progress_jobs(self) -> List[VariantGenerationJob]:
        """Get all in-progress jobs."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE status = 'in_progress'
        """)
        return [VariantGenerationJob.from_row(row) for row in rows]

    def delete_job(self, job_id: int) -> bool:
        """Delete a job from the queue. Returns True if deleted."""
        result = self.db.execute(f"DELETE FROM {self.table} WHERE id = ?", (job_id,))
        self.db.commit()
        return result.rowcount > 0

    def get_stats(self, business_type: Optional[str] = None) -> dict:
        """Get job statistics, optionally filtered by business type."""
        if business_type:
            rows = self.db.fetchall(f"""
                SELECT status, COUNT(*) as count FROM {self.table}
                WHERE business_type = ?
                GROUP BY status
            """, (business_type,))
        else:
            rows = self.db.fetchall(f"""
                SELECT status, COUNT(*) as count FROM {self.table}
                GROUP BY status
            """)
        return {row['status']: row['count'] for row in rows}

    def get_jobs_for_business_type(self, business_type: str) -> List[VariantGenerationJob]:
        """Get all jobs for a business type."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE business_type = ?
        """, (business_type,))
        return [VariantGenerationJob.from_row(dict(row)) for row in rows]

    def delete_for_business_type(self, business_type: str) -> int:
        """Delete all queue jobs for a business type and return count deleted."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE business_type = ?
        """, (business_type,))
        count = result['count'] if result else 0
        self.db.execute(f"DELETE FROM {self.table} WHERE business_type = ?", (business_type,))
        self.db.commit()
        return count

    def cleanup_failed_jobs(self) -> int:
        """Delete all failed and cancelled jobs. Returns count deleted."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE status IN ('failed', 'cancelled')
        """)
        count = result['count'] if result else 0
        if count > 0:
            self.db.execute(f"DELETE FROM {self.table} WHERE status IN ('failed', 'cancelled')")
            self.db.commit()
        return count


class SetupStatusRepository:
    """Repository for business type setup status operations."""

    def __init__(self, db: DatabaseConnection):
        self.db = db
        self.table = "business_type_setup_status"

    def get_or_create(self, business_type: str) -> BusinessTypeSetupStatus:
        """Get or create a setup status record for a business type."""
        row = self.db.fetchone(
            f"SELECT * FROM {self.table} WHERE business_type = ?",
            (business_type,)
        )
        if row:
            return BusinessTypeSetupStatus.from_row(row)

        # Create new record
        self.db.execute(f"""
            INSERT INTO {self.table} (business_type)
            VALUES (?)
        """, (business_type,))
        self.db.commit()

        row = self.db.fetchone(
            f"SELECT * FROM {self.table} WHERE business_type = ?",
            (business_type,)
        )
        return BusinessTypeSetupStatus.from_row(row)

    def is_ready_for_sales(self, business_type: str) -> bool:
        """Check if a business type is ready for sales."""
        result = self.db.fetchone(f"""
            SELECT is_ready_for_sales FROM {self.table}
            WHERE business_type = ?
        """, (business_type,))
        return bool(result and result['is_ready_for_sales'])

    def set_master_generated(self, business_type: str, master_path: str) -> None:
        """Mark master template as generated."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET master_template_generated = 1,
                master_template_path = ?,
                updated_at = ?
            WHERE business_type = ?
        """, (master_path, datetime.now().isoformat(), business_type))
        self.db.commit()

    def set_variants_queued(self, business_type: str, count: int) -> None:
        """Set the number of variants queued for generation."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET variants_queued = ?, updated_at = ?
            WHERE business_type = ?
        """, (count, datetime.now().isoformat(), business_type))
        self.db.commit()

    def increment_variants_completed(self, business_type: str) -> int:
        """Increment the variants completed count. Returns new count."""
        with self.db.transaction() as conn:
            conn.execute(f"""
                UPDATE {self.table}
                SET variants_completed = variants_completed + 1,
                    updated_at = ?
                WHERE business_type = ?
            """, (datetime.now().isoformat(), business_type))

            result = conn.execute(f"""
                SELECT variants_completed, variants_queued FROM {self.table}
                WHERE business_type = ?
            """, (business_type,)).fetchone()

            if result:
                completed = result['variants_completed']
                queued = result['variants_queued']

                # Auto-mark as ready when all variants complete
                if completed >= queued and queued > 0:
                    conn.execute(f"""
                        UPDATE {self.table}
                        SET is_ready_for_sales = 1, updated_at = ?
                        WHERE business_type = ?
                    """, (datetime.now().isoformat(), business_type))

                return completed
        return 0

    def mark_ready_for_sales(self, business_type: str) -> None:
        """Explicitly mark a business type as ready for sales."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET is_ready_for_sales = 1, updated_at = ?
            WHERE business_type = ?
        """, (datetime.now().isoformat(), business_type))
        self.db.commit()

    def decrement_variants_completed(self, business_type: str) -> int:
        """Decrement the variants completed count (e.g. when regenerating). Returns new count."""
        with self.db.transaction() as conn:
            # Only decrement if > 0
            conn.execute(f"""
                UPDATE {self.table}
                SET variants_completed = MAX(0, variants_completed - 1),
                    updated_at = ?
                WHERE business_type = ?
            """, (datetime.now().isoformat(), business_type))

            result = conn.execute(f"""
                SELECT variants_completed FROM {self.table}
                WHERE business_type = ?
            """, (business_type,)).fetchone()

            return result['variants_completed'] if result else 0

    def get_progress(self, business_type: str) -> Tuple[int, int]:
        """Get (completed, queued) progress for a business type."""
        result = self.db.fetchone(f"""
            SELECT variants_completed, variants_queued FROM {self.table}
            WHERE business_type = ?
        """, (business_type,))
        if result:
            return (result['variants_completed'], result['variants_queued'])
        return (0, 0)
