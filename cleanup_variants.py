"""Cleanup database entries for deleted template variants (11+)."""

import sqlite3
import re
from pathlib import Path

def cleanup_variants(db_path: str, business_type: str, max_variant_num: int = 10):
    """Delete variant entries where variant number > max_variant_num."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    # Get all variants
    cursor.execute(f"SELECT id, variant_name, status FROM template_variants_{business_type}")
    all_variants = cursor.fetchall()

    print(f"\n=== BEFORE CLEANUP ===")
    print(f"Total variants: {len(all_variants)}")
    for v in all_variants:
        print(f"  ID {v['id']}: {v['variant_name']} ({v['status']})")

    # Find variants to delete (number > max_variant_num)
    variants_to_delete = []
    for v in all_variants:
        match = re.search(r'variant_(\d+)', v['variant_name'])
        if match:
            num = int(match.group(1))
            if num > max_variant_num:
                variants_to_delete.append((v['id'], v['variant_name'], num))

    if not variants_to_delete:
        print(f"\n[green]No variants to delete (all are variant_{max_variant_num} or below)[/green]")
        conn.close()
        return

    print(f"\n=== VARIANTS TO DELETE ===")
    for vid, vname, vnum in variants_to_delete:
        print(f"  ID {vid}: {vname} (variant number {vnum})")

    # Delete from template_variants table
    variant_ids = [vid for vid, _, _ in variants_to_delete]
    placeholders = ','.join('?' * len(variant_ids))
    cursor.execute(f"DELETE FROM template_variants_{business_type} WHERE id IN ({placeholders})", variant_ids)
    deleted_variants = cursor.rowcount

    # Delete from variant_generation_queue
    variant_names = [vname for _, vname, _ in variants_to_delete]
    placeholders = ','.join('?' * len(variant_names))
    cursor.execute(f"DELETE FROM variant_generation_queue WHERE business_type = ? AND variant_name IN ({placeholders})",
                   [business_type] + variant_names)
    deleted_queue_jobs = cursor.rowcount

    conn.commit()

    # Get remaining variants
    cursor.execute(f"SELECT id, variant_name, status FROM template_variants_{business_type}")
    remaining_variants = cursor.fetchall()

    print(f"\n=== AFTER CLEANUP ===")
    print(f"Deleted {deleted_variants} variant entries")
    print(f"Deleted {deleted_queue_jobs} queue job entries")
    print(f"Remaining variants: {len(remaining_variants)}")
    for v in remaining_variants:
        print(f"  ID {v['id']}: {v['variant_name']} ({v['status']})")

    conn.close()

if __name__ == "__main__":
    db_path = Path(__file__).parent / "data" / "websiteseller.db"
    cleanup_variants(str(db_path), "plumber", max_variant_num=10)
    print("\n[green]Cleanup complete![/green]")
