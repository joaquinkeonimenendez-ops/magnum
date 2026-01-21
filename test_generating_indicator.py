"""Test the "(Generating...)" indicator by queuing a variant job."""

import sqlite3
from pathlib import Path

def test_indicator():
    """Queue a test job and show how the indicator will look."""

    db_path = Path(__file__).parent / "data" / "websiteseller.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    business_type = "plumber"

    # Check current available count
    cursor.execute(f"""
        SELECT COUNT(*) as count FROM template_variants_{business_type}
        WHERE status = 'available'
    """)
    available = cursor.fetchone()['count']

    # Check if any jobs are pending/in-progress
    cursor.execute("""
        SELECT COUNT(*) as count FROM variant_generation_queue
        WHERE business_type = ? AND status IN ('pending', 'in_progress')
    """, (business_type,))
    generating = cursor.fetchone()['count']

    print("\n" + "="*60)
    print("VARIANT GENERATION INDICATOR TEST")
    print("="*60)

    print(f"\nCurrent State:")
    print(f"  Available variants: {available}")
    print(f"  Jobs generating: {generating}")

    print(f"\nDisplay in Sales Mode:")
    if generating > 0:
        print(f"  Available variants: {available}/10 (Generating...)")
    else:
        print(f"  Available variants: {available}/10")

    # Queue a test job
    print(f"\n\nQueuing variant_11 as a test...")
    try:
        cursor.execute("""
            INSERT INTO variant_generation_queue
            (business_type, variant_name, style_index, status)
            VALUES (?, 'variant_11', 0, 'pending')
        """, (business_type,))
        conn.commit()
        print("  [OK] Queued variant_11")

        # Check again
        cursor.execute("""
            SELECT COUNT(*) as count FROM variant_generation_queue
            WHERE business_type = ? AND status IN ('pending', 'in_progress')
        """, (business_type,))
        generating = cursor.fetchone()['count']

        print(f"\nAfter Queuing:")
        print(f"  Jobs generating: {generating}")
        print(f"\nDisplay in Sales Mode:")
        print(f"  Available variants: {available}/10 (Generating...)")

        # Clean up - delete the test job
        print(f"\nCleaning up test job...")
        cursor.execute("""
            DELETE FROM variant_generation_queue
            WHERE business_type = ? AND variant_name = 'variant_11'
        """, (business_type,))
        conn.commit()
        print("  [OK] Cleaned up")

    except Exception as e:
        print(f"  [ERROR] {e}")
        # Try to clean up anyway
        cursor.execute("""
            DELETE FROM variant_generation_queue
            WHERE business_type = ? AND variant_name = 'variant_11'
        """, (business_type,))
        conn.commit()

    print("\n" + "="*60)

    conn.close()

if __name__ == "__main__":
    test_indicator()
