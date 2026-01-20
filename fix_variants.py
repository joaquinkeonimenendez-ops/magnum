#!/usr/bin/env python3
"""
Script to mark all existing variant folders as completed in the database.
This allows testing demos even if Claude generation was interrupted.
"""

import sqlite3
import os
from pathlib import Path

DB_PATH = "data/websiteseller.db"
TEMPLATES_DIR = Path("templates/plumber")
BUSINESS_TYPE = "plumber"

def main():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    
    # Find all variant folders on disk (excluding _master)
    variant_folders = [
        d for d in TEMPLATES_DIR.iterdir() 
        if d.is_dir() and d.name.startswith("variant_")
    ]
    print(f"Found {len(variant_folders)} variant folders on disk")
    
    # Check what's in the database
    c.execute("SELECT COUNT(*) FROM template_variants_plumber")
    db_count = c.fetchone()[0]
    print(f"Found {db_count} variants in database")
    
    # Check queue status
    c.execute("SELECT status, COUNT(*) as cnt FROM variant_generation_queue WHERE business_type=? GROUP BY status", (BUSINESS_TYPE,))
    queue_stats = c.fetchall()
    print(f"Queue status: {[(r['status'], r['cnt']) for r in queue_stats]}")
    
    # For each variant folder, ensure it exists in the database
    added = 0
    for folder in sorted(variant_folders):
        variant_name = folder.name
        folder_path = str(folder)
        
        # Correct relative path format for TemplateRenderer
        relative_path = f"{BUSINESS_TYPE}/{variant_name}"
        
        # Check if already exists
        c.execute(
            "SELECT id FROM template_variants_plumber WHERE variant_name = ?",
            (variant_name,)
        )
        existing = c.fetchone()
        
        if not existing:
            # Add to database as available
            c.execute("""
                INSERT INTO template_variants_plumber 
                (variant_name, folder_path, status, times_used, created_at)
                VALUES (?, ?, 'available', 0, datetime('now'))
            """, (variant_name, relative_path))
            added += 1
            print(f"  Added: {variant_name}")
        else:
            print(f"  Already exists: {variant_name}")
    
    # Mark all pending/in_progress queue jobs as completed
    c.execute("""
        UPDATE variant_generation_queue 
        SET status = 'completed', completed_at = datetime('now')
        WHERE business_type = ? AND status IN ('pending', 'in_progress')
    """, (BUSINESS_TYPE,))
    completed_jobs = c.rowcount
    print(f"\nMarked {completed_jobs} queue jobs as completed")
    
    # Update setup status to mark as ready for sales
    c.execute("""
        UPDATE business_type_setup_status 
        SET is_ready_for_sales = 1,
            variants_completed = variants_queued,
            updated_at = datetime('now')
        WHERE business_type = ?
    """, (BUSINESS_TYPE,))
    print(f"Marked {BUSINESS_TYPE} as ready for sales")
    
    conn.commit()
    conn.close()
    
    print(f"\n✓ Done! Added {added} new variants, marked {completed_jobs} jobs as completed")
    print(f"You should now be able to run the app and test demos.")

if __name__ == "__main__":
    main()
