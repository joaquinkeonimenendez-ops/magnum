"""Unretire all variants and reassign queue positions."""

import sqlite3
import re
from pathlib import Path

def unretire_all_variants(db_path: str, business_type: str):
    """Unretire all variants and reassign queue positions 1-5."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    # Get current state
    cursor.execute(f"SELECT id, variant_name, status, queue_position FROM template_variants_{business_type}")
    before = cursor.fetchall()

    print(f"\n=== BEFORE UNRETIRE ===")
    for v in before:
        print(f"  ID {v['id']}: {v['variant_name']} - status={v['status']}, queue_pos={v['queue_position']}")

    # Unretire all variants and fix variant_name
    cursor.execute(f"""
        UPDATE template_variants_{business_type}
        SET status = 'available',
            retired_at = NULL,
            retired_to_customer = NULL,
            queue_position = NULL,
            variant_name = REPLACE(variant_name, '_retired', '')
        WHERE status = 'retired'
    """)
    unretired_count = cursor.rowcount
    conn.commit()

    print(f"\n[green]Unretired {unretired_count} variants[/green]")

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
    print(f"Found {len(variants_with_numbers)} available variants")

    # Assign queue positions to first 10
    for i, (num, variant_id, vname) in enumerate(variants_with_numbers[:10], 1):
        cursor.execute(f"UPDATE template_variants_{business_type} SET queue_position = ? WHERE id = ?", (i, variant_id))
        print(f"  Position {i}: {vname} (ID {variant_id})")

    conn.commit()

    # Get final state
    cursor.execute(f"SELECT id, variant_name, status, queue_position FROM template_variants_{business_type} ORDER BY queue_position")
    after = cursor.fetchall()

    print(f"\n=== AFTER UNRETIRE ===")
    for v in after:
        print(f"  ID {v['id']}: {v['variant_name']} - status={v['status']}, queue_pos={v['queue_position']}")

    assigned_count = sum(1 for v in after if v['queue_position'] is not None)
    print(f"\n[green]Assigned {assigned_count} variants to queue positions 1-10[/green]")

    conn.close()

if __name__ == "__main__":
    db_path = Path(__file__).parent / "data" / "websiteseller.db"
    unretire_all_variants(str(db_path), "plumber")
    print("\n[green]All variants unretired and ready to use![/green]")
