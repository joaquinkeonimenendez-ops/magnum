"""Test the complete variant generation and rotation system."""

import sqlite3
from pathlib import Path

def test_variant_system():
    """Test variant numbering, queue positions, and database state."""

    db_path = Path(__file__).parent / "data" / "websiteseller.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    print("=" * 80)
    print("VARIANT SYSTEM STATUS CHECK")
    print("=" * 80)

    # 1. Check all variants
    cursor.execute("""
        SELECT variant_name, folder_path, status, queue_position, times_used
        FROM template_variants_plumber
        ORDER BY
            CASE WHEN queue_position IS NULL THEN 999 ELSE queue_position END,
            CAST(SUBSTR(variant_name, 9) AS INTEGER)
    """)
    variants = cursor.fetchall()

    print("\n[ALL VARIANTS]")
    print(f"{'Variant':<15} {'Status':<12} {'Queue Pos':<10} {'Times Used':<12} {'Path'}")
    print("-" * 100)
    for v in variants:
        qpos = str(v['queue_position']) if v['queue_position'] is not None else '-'
        # Check if path is relative (correct) or absolute (wrong)
        path_ok = "[OK]" if not v['folder_path'].startswith('C:') else "[ABSOLUTE PATH!]"
        print(f"{v['variant_name']:<15} {v['status']:<12} {qpos:<10} {v['times_used']:<12} {v['folder_path']} {path_ok}")

    # 2. Check available variants count
    cursor.execute("""
        SELECT COUNT(*) as count FROM template_variants_plumber
        WHERE status = 'available'
    """)
    available_count = cursor.fetchone()['count']

    # 3. Check queue positions 1-10
    cursor.execute("""
        SELECT queue_position, variant_name FROM template_variants_plumber
        WHERE queue_position BETWEEN 1 AND 10
        ORDER BY queue_position
    """)
    queue_variants = cursor.fetchall()

    print(f"\n[QUEUE POSITIONS - Current Rotation]")
    for qv in queue_variants:
        print(f"  Position {qv['queue_position']}: {qv['variant_name']}")

    # 4. Check pending generation jobs
    cursor.execute("""
        SELECT variant_name, status, created_at
        FROM variant_generation_queue
        WHERE business_type = 'plumber'
        ORDER BY created_at DESC
        LIMIT 5
    """)
    jobs = cursor.fetchall()

    print(f"\n[GENERATION QUEUE]")
    if jobs:
        for job in jobs:
            print(f"  {job['variant_name']}: {job['status']} (queued: {job['created_at']})")
    else:
        print("  No pending jobs")

    # 5. Check filesystem vs database
    templates_dir = Path(__file__).parent / "templates" / "plumber"
    filesystem_variants = []
    if templates_dir.exists():
        for item in templates_dir.iterdir():
            if item.is_dir() and item.name.startswith('variant_'):
                if (item / "index.html").exists():
                    filesystem_variants.append(item.name)

    db_variant_names = [v['variant_name'] for v in variants]

    print(f"\n[FILESYSTEM vs DATABASE]")
    print(f"  Filesystem variants: {len(filesystem_variants)}")
    print(f"  Database variants: {len(db_variant_names)}")

    # Variants on disk but not in DB
    missing_in_db = set(filesystem_variants) - set(db_variant_names)
    if missing_in_db:
        print(f"  [WARNING] On disk but NOT in DB: {', '.join(sorted(missing_in_db))}")

    # Variants in DB but not on disk
    missing_on_disk = set(db_variant_names) - set(filesystem_variants)
    if missing_on_disk:
        print(f"  [WARNING] In DB but NOT on disk: {', '.join(sorted(missing_on_disk))}")

    if not missing_in_db and not missing_on_disk:
        print(f"  [OK] Filesystem and database are in sync!")

    # 6. Summary
    print(f"\n[SUMMARY]")
    print(f"  Available variants: {available_count}/10")
    if available_count >= 10:
        print(f"  [OK] System ready for sales")
    else:
        print(f"  [WARNING] Need {10 - available_count} more variant(s)")
        print(f"  Variants will be auto-queued when sales are made")

    print("\n" + "=" * 80)

    conn.close()

if __name__ == "__main__":
    test_variant_system()
