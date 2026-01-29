"""Variant rotation logic for handling sales."""

import shutil
import logging
from pathlib import Path
from datetime import datetime

from ..database.models import Lead, Demo
from ..database.repository import (
    TemplateVariantRepository,
    DemoRepository,
    LeadRepository,
    PhotoRepository,
    EnrichedDataRepository,
    VariantGenerationQueueRepository
)
from ..demos.builder import DemoBuilder

logger = logging.getLogger("rotation")


def on_sale(
    db,
    business_type: str,
    lead: Lead,
    builder: DemoBuilder,
    variant_repo: TemplateVariantRepository,
    demo_repo: DemoRepository,
    lead_repo: LeadRepository,
    include_all_leads: bool = False,
    customer_name: str = None,
    preserve_statuses: tuple = ("sold",),
):
    """
    Handle variant rotation when a lead is sold or a variant is retired.

    Steps:
    1. Get the sold variant from lead's primary demo
    2. Retire it (set status='retired', record customer name)
    3. Delete all primary demos using this variant (from disk and DB)
    4. Promote backups to primaries for affected leads
    5. Shift queue positions (2→1, 3→2, etc.)
    6. Generate new backups for leads that need them
    7. Queue Claude job for replacement variant

    Args:
        include_all_leads: If True, include all leads in backup regeneration (for retirement).
                           If False (default), skip the triggering lead (for sales).
        customer_name: Name to record for the retired variant. Defaults to lead.business_name.
    """
    # Determine which lead to skip (None = don't skip any)
    skip_lead_id = None if include_all_leads else lead.id

    # Default customer_name to lead's business name
    if customer_name is None:
        customer_name = lead.business_name

    logger.info(f"Processing rotation for lead {lead.business_name} (ID: {lead.id})")

    # 1. Get the sold variant from lead's primary demo
    primary_demo = demo_repo.get_primary_for_lead(lead.id)
    if not primary_demo:
        logger.warning(f"Lead {lead.id} has no primary demo, checking for backup...")
        backup_demo = demo_repo.get_backup_for_lead(lead.id)
        if backup_demo:
            primary_demo = backup_demo
            logger.info("Using backup demo as sold variant")
        else:
            logger.error("Sold lead has no demo! Cannot rotate variants.")
            return

    variant_id = primary_demo.template_variant_id
    logger.info(f"Sold variant ID: {variant_id}")

    # 2. Retire the variant in database and rename folder
    logger.info(f"Retiring variant {variant_id} for customer {customer_name}...")

    # Get variant info before retiring (for folder rename)
    variant = variant_repo.get_by_id(variant_id)

    variant_repo.retire_and_shift(variant_id, customer_name)

    # Rename folder to add _retired suffix (don't touch database)
    if variant and builder.templates_dir:
        old_folder = builder.templates_dir / business_type / variant.variant_name
        new_folder = builder.templates_dir / business_type / f"{variant.variant_name}_retired"
        if old_folder.exists() and not new_folder.exists():
            try:
                old_folder.rename(new_folder)
                logger.info(f"Renamed folder: {variant.variant_name} -> {variant.variant_name}_retired")
            except Exception as e:
                logger.warning(f"Failed to rename folder {variant.variant_name}: {e}")

    # 3. Delete primary demos for NON-preserved leads (all unsold leads rotate together)
    # IMPORTANT: Exclude preserved statuses - their demos should be preserved
    logger.info(f"Deleting primary demos for non-preserved leads (preserving {preserve_statuses})...")

    # Get demos for non-sold leads only (join with leads table to check status)
    placeholders = ",".join("?" for _ in preserve_statuses)
    demos_to_cleanup = db.fetchall(
        f"""
        SELECT d.* FROM demos_{business_type} d
        JOIN leads_{business_type} l ON d.lead_id = l.id
        WHERE d.demo_type = 'primary' AND l.status NOT IN ({placeholders})
        """,
        preserve_statuses,
    )

    # Delete index.html files (keep folders and backup.html)
    for row in demos_to_cleanup:
        demo = Demo.from_row(row)
        try:
            index_file = Path(demo.output_folder) / "index.html"
            if index_file.exists():
                index_file.unlink()
                logger.info(f"Deleted index.html from: {demo.output_folder}")
        except Exception as e:
            logger.error(f"Failed to delete index.html from {demo.output_folder}: {e}")

    # Delete primaries for non-sold leads only (not the ones belonging to sold customers)
    affected_lead_ids = [row['lead_id'] for row in demos_to_cleanup if row['lead_id']]
    if affected_lead_ids:
        placeholders = ','.join('?' * len(affected_lead_ids))
        db.execute(f"""
            DELETE FROM demos_{business_type}
            WHERE demo_type = 'primary' AND lead_id IN ({placeholders})
        """, tuple(affected_lead_ids))
        db.commit()

    # 4. Promote backups to primaries for non-sold leads
    logger.info(f"Promoting backups for {len(affected_lead_ids)} non-sold leads...")

    leads_needing_backups = []
    for lid in affected_lead_ids:
        # Skip the specified lead (typically the sold lead, or None to include all)
        if skip_lead_id is not None and lid == skip_lead_id:
            continue

        # Get backup demo to find its folder
        backup_demo = demo_repo.get_backup_for_lead(lid)
        if backup_demo:
            # Rename backup.html to index.html
            try:
                folder = Path(backup_demo.output_folder)
                backup_file = folder / "backup.html"
                index_file = folder / "index.html"

                if backup_file.exists():
                    # Rename backup.html to index.html (CSS is inline, no assets to copy)
                    backup_file.rename(index_file)
                    logger.info(f"Renamed backup.html to index.html for lead {lid}")

                    # Update database: mark backup as primary
                    success = demo_repo.promote_backup(lid)
                    if success:
                        # Get the newly promoted primary demo to update lead record
                        new_primary = demo_repo.get_primary_for_lead(lid)
                        if new_primary:
                            lead_repo.update_demo(lid, new_primary.id, new_primary.local_url)
                            leads_needing_backups.append(lid)
                else:
                    logger.warning(f"backup.html not found for lead {lid}")
            except Exception as e:
                logger.error(f"Failed to promote backup for lead {lid}: {e}")
        else:
            logger.warning(f"Lead {lid} had primary deleted but no backup found!")

    # 5. Generate new backups for affected leads
    logger.info(f"Generating new backups for {len(leads_needing_backups)} leads...")

    # Get the new backup variant (what's now at queue_position=2)
    next_variant = variant_repo.get_next()

    if next_variant:
        photo_repo = PhotoRepository(db, business_type)
        enriched_repo = EnrichedDataRepository(db, business_type)

        for lid in leads_needing_backups:
            try:
                target_lead = lead_repo.get_by_id(lid)
                if not target_lead:
                    continue

                # Get the primary demo to reuse its folder
                primary_demo = demo_repo.get_primary_for_lead(lid)
                if not primary_demo:
                    logger.warning(f"Lead {lid} has no primary demo, cannot create backup")
                    continue

                photos = photo_repo.get_by_lead(lid)
                enriched = enriched_repo.get_by_lead(lid)

                # Generate new backup demo (reuses primary's folder)
                demo = builder.build_demo(
                    target_lead,
                    next_variant,
                    photos,
                    enriched,
                    demo_type='backup',
                    primary_demo=primary_demo
                )
                if demo:
                    demo_repo.create(demo)
                    variant_repo.mark_used(next_variant.id)
                    logger.info(f"Generated new backup for {target_lead.business_name}")

            except Exception as e:
                logger.error(f"Failed to generate backup for lead {lid}: {e}")
    else:
        logger.warning("No next variant available! Cannot generate backups.")

    # 6. Variant generation will be handled by sales_mode._ensure_minimum_variants()
    logger.info(f"Rotation complete.")
