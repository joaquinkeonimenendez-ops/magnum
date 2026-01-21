"""Fix duplicate variant_10 and reassign queue positions."""

import sqlite3
import re
from pathlib import Path

def fix_duplicates(db_path: str, business_type: str):
    """Remove duplicate variants and reassign queue positions."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    # Find duplicates
    cursor.execute(f"""
        SELECT variant_name, COUNT(*) as count, GROUP_CONCAT(id) as ids
        FROM template_variants_{business_type}
        WHERE status = 'available'
        GROUP BY variant_name
        HAVING count > 1
    """)
    duplicates = cursor.fetchall()

    print(f"\n=== DUPLICATES FOUND ===")
    for dup in duplicates:
        print(f"  {dup['variant_name']}: {dup['count']} copies (IDs: {dup['ids']})")

    # Delete duplicates (keep the one with higher ID)
    for dup in duplicates:
        ids = [int(x) for x in dup['ids'].split(',')]
        ids.sort()
        # Keep the last (highest) ID, delete the rest
        ids_to_delete = ids[:-1]
        for vid in ids_to_delete:
            cursor.execute(f"DELETE FROM template_variants_{business_type} WHERE id = ?", (vid,))
            print(f"  Deleted duplicate ID {vid} ({dup['variant_name']})")

    conn.commit()

    # Clear all queue positions
    cursor.execute(f"UPDATE template_variants_{business_type} SET queue_position = NULL")
    conn.commit()

    # Get all available variants
    cursor.execute(f"""
        SELECT id, variant_name FROM template_variants_{business_type}
        WHERE status = 'available'
    """)
    available = cursor.fetchall()

    # Extract number from variant_name and sort
    variants_with_numbers = []
    for v in available:
        match = re.search(r'variant_(\d+)', v['variant_name'])
        if match:
            num = int(match.group(1))
            variants_with_numbers.append((num, v['id'], v['variant_name']))

    # Sort by variant number
    variants_with_numbers.sort(key=lambda x: x[0])

    print(f"\n=== REASSIGNING QUEUE POSITIONS ===")
    print(f"Available variants: {len(variants_with_numbers)}")

    # Assign queue positions to first 5
    for i, (num, variant_id, vname) in enumerate(variants_with_numbers[:5], 1):
        cursor.execute(f"UPDATE template_variants_{business_type} SET queue_position = ? WHERE id = ?", (i, variant_id))
        print(f"  Position {i}: {vname} (ID {variant_id})")

    conn.commit()

    # Get final state
    cursor.execute(f"""
        SELECT id, variant_name, status, queue_position
        FROM template_variants_{business_type}
        ORDER BY
            CASE WHEN queue_position IS NULL THEN 999 ELSE queue_position END,
            CAST(SUBSTR(variant_name, 9) AS INTEGER)
    """)
    final = cursor.fetchall()

    print(f"\n=== FINAL STATE ===")
    for v in final:
        qpos = v['queue_position'] if v['queue_position'] is not None else '-'
        print(f"  ID {v['id']}: {v['variant_name']} (queue_pos={qpos})")

    conn.close()

if __name__ == "__main__":
    db_path = Path(__file__).parent / "data" / "websiteseller.db"
    fix_duplicates(str(db_path), "plumber")
    print("\n[green]Fixed duplicates and reassigned queue positions![/green]")
