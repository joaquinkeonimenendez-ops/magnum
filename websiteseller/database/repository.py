"""Repository pattern for database operations."""

from datetime import datetime, date
from typing import Optional, List, Tuple
import json

from .connection import DatabaseConnection
from .models import (
    Lead, LeadStatus, Interaction, InteractionType,
    TemplateVariant, Photo, Demo, DemoStatus,
    EnrichedData, BusinessType, ImportResult
)


class LeadRepository:
    """Repository for lead operations."""

    def __init__(self, db: DatabaseConnection, business_type: str):
        self.db = db
        self.business_type = business_type
        self.table = f"leads_{business_type}"
        self.interactions_table = f"interactions_{business_type}"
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
        # First try to get a 'new' lead
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE status = 'new'
            ORDER BY priority_score DESC
            LIMIT 1
        """)
        if row:
            return Lead.from_row(row)

        # Then try 'ignored' leads, ordered by ignore_count (least ignored first)
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            WHERE status = 'ignored'
            ORDER BY ignore_count ASC, priority_score DESC
            LIMIT 1
        """)
        return Lead.from_row(row) if row else None

    def get_all_pending(self, limit: int = None, offset: int = 0) -> List[Lead]:
        """Get all contactable leads: new first, then ignored."""
        query = f"""
            SELECT * FROM {self.table}
            WHERE status IN ('new', 'ignored')
            ORDER BY
                CASE WHEN status = 'new' THEN 0 ELSE 1 END,
                ignore_count ASC,
                priority_score DESC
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
        # Use subquery to get only leads in top N that need demos
        rows = self.db.fetchall(f"""
            SELECT * FROM (
                SELECT * FROM {self.table}
                WHERE status IN ('new', 'ignored')
                ORDER BY
                    CASE WHEN status = 'new' THEN 0 ELSE 1 END,
                    ignore_count ASC,
                    priority_score DESC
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
        """Get count of leads by status."""
        rows = self.db.fetchall(f"""
            SELECT status, COUNT(*) as count
            FROM {self.table}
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
        """Mark lead as enriched."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET is_enriched = 1, enriched_at = ?, updated_at = ?
            WHERE id = ?
        """, (datetime.now().isoformat(), datetime.now().isoformat(), lead_id))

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

        # Add to ignore history
        history = lead.ignore_history.copy()
        history.append(now.strftime("%Y-%m-%d %H:%M"))
        history_json = json.dumps(history)

        old_status = lead.status.value

        with self.db.transaction() as conn:
            conn.execute(f"""
                UPDATE {self.table}
                SET status = 'ignored',
                    ignore_count = ?,
                    ignore_history = ?,
                    status_updated_at = ?,
                    updated_at = ?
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
        """Auto-reject a lead that has been ignored too many times."""
        now = datetime.now()
        reject_notes = notes or "Auto-rejected after too many ignores"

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
                VALUES (?, 'status_change', 'ignored', 'rejected', ?)
            """, (lead_id, reject_notes))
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
        """Bulk import leads with deduplication."""
        result = ImportResult(total_rows=len(leads), batch_id=batch_id)

        for lead in leads:
            lead.import_batch_id = batch_id
            try:
                self.create(lead)
                result.imported += 1
            except Exception as e:
                if "UNIQUE constraint failed" in str(e):
                    result.duplicates_skipped += 1
                else:
                    result.errors.append(f"{lead.business_name}: {e}")

        return result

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

    def get_all(self) -> List[TemplateVariant]:
        """Get all template variants."""
        rows = self.db.fetchall(f"SELECT * FROM {self.table} ORDER BY variant_name")
        return [TemplateVariant.from_row(row) for row in rows]

    def get_available(self) -> List[TemplateVariant]:
        """Get available (not recently used) template variants."""
        rows = self.db.fetchall(f"""
            SELECT * FROM {self.table}
            WHERE is_available = 1
            ORDER BY times_used ASC, last_used_at ASC NULLS FIRST
        """)
        return [TemplateVariant.from_row(row) for row in rows]

    def get_least_used(self) -> Optional[TemplateVariant]:
        """Get the least recently used variant for recycling."""
        row = self.db.fetchone(f"""
            SELECT * FROM {self.table}
            ORDER BY last_used_at ASC NULLS FIRST, times_used ASC
            LIMIT 1
        """)
        return TemplateVariant.from_row(row) if row else None

    def get_by_id(self, variant_id: int) -> Optional[TemplateVariant]:
        """Get variant by ID."""
        row = self.db.fetchone(f"SELECT * FROM {self.table} WHERE id = ?", (variant_id,))
        return TemplateVariant.from_row(row) if row else None

    def create(self, variant: TemplateVariant) -> int:
        """Create a new template variant."""
        color_scheme_json = json.dumps(variant.color_scheme) if variant.color_scheme else None
        cursor = self.db.execute(f"""
            INSERT INTO {self.table}
            (variant_name, folder_path, style_description, color_scheme)
            VALUES (?, ?, ?, ?)
        """, (variant.variant_name, variant.folder_path, variant.style_description, color_scheme_json))
        self.db.commit()
        return cursor.lastrowid

    def mark_used(self, variant_id: int) -> None:
        """Mark a variant as used (increment counter, update timestamp)."""
        self.db.execute(f"""
            UPDATE {self.table}
            SET times_used = times_used + 1, last_used_at = ?
            WHERE id = ?
        """, (datetime.now().isoformat(), variant_id))
        self.db.commit()

    def count(self) -> int:
        """Get total count of variants."""
        result = self.db.fetchone(f"SELECT COUNT(*) as count FROM {self.table}")
        return result['count'] if result else 0

    def count_available(self) -> int:
        """Get count of available variants."""
        result = self.db.fetchone(f"""
            SELECT COUNT(*) as count FROM {self.table}
            WHERE is_available = 1
        """)
        return result['count'] if result else 0


class DemoRepository:
    """Repository for demo operations."""

    def __init__(self, db: DatabaseConnection, business_type: str):
        self.db = db
        self.business_type = business_type
        self.table = f"demos_{business_type}"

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
             public_url, status, is_buffer_item, buffer_position)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            demo.lead_id, demo.template_variant_id, demo.slug,
            demo.output_folder, demo.local_url, demo.public_url,
            demo.status.value, int(demo.is_buffer_item), demo.buffer_position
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

        existing = self.get_by_lead(data.lead_id)
        if existing:
            self.db.execute(f"""
                UPDATE {self.table}
                SET hours_json = ?, website = ?, description = ?,
                    categories = ?, attributes = ?, photo_count = ?,
                    scraped_at = ?
                WHERE lead_id = ?
            """, (hours_json, data.website, data.description,
                  categories_json, attributes_json, data.photo_count,
                  datetime.now().isoformat(), data.lead_id))
            self.db.commit()
            return existing.id
        else:
            cursor = self.db.execute(f"""
                INSERT INTO {self.table}
                (lead_id, hours_json, website, description, categories,
                 attributes, photo_count)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (data.lead_id, hours_json, data.website, data.description,
                  categories_json, attributes_json, data.photo_count))
            self.db.commit()
            return cursor.lastrowid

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
        """Get statistics for a business type."""
        leads_table = f"leads_{name}"

        total = self.db.fetchone(f"SELECT COUNT(*) as count FROM {leads_table}")
        new = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE status = 'new'"
        )
        sold = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE status = 'sold'"
        )
        ignored = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE status = 'ignored'"
        )
        follow_up = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE status = 'follow_up'"
        )
        rejected = self.db.fetchone(
            f"SELECT COUNT(*) as count FROM {leads_table} WHERE status = 'rejected'"
        )

        return {
            'total': total['count'] if total else 0,
            'new': new['count'] if new else 0,
            'sold': sold['count'] if sold else 0,
            'ignored': ignored['count'] if ignored else 0,
            'follow_up': follow_up['count'] if follow_up else 0,
            'rejected': rejected['count'] if rejected else 0,
        }
