"""Fix slugs for promoted backup demos that still have -backup suffix."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("Fixing promoted backup slugs...")
print("=" * 70)

# Find primary demos with -backup suffix (these were promoted but slug wasn't updated)
bad_slugs = db.fetchall("""
    SELECT id, lead_id, slug, demo_type
    FROM demos_plumber
    WHERE demo_type = 'primary' AND slug LIKE '%-backup'
""")

if bad_slugs:
    print(f"Found {len(bad_slugs)} primary demos with -backup suffix:")
    for demo in bad_slugs:
        print(f"  Demo {demo['id']} (Lead {demo['lead_id']}): {demo['slug']}")

    print(f"\nFixing slugs...")
    db.execute("""
        UPDATE demos_plumber
        SET slug = REPLACE(slug, '-backup', '')
        WHERE demo_type = 'primary' AND slug LIKE '%-backup'
    """)
    db.commit()
    print(f"Fixed {len(bad_slugs)} slugs")
else:
    print("No primary demos with -backup suffix found")

# Also delete any leftover backup demos (they should have been deleted during rotation)
leftover_backups = db.fetchall("""
    SELECT id, lead_id, slug
    FROM demos_plumber
    WHERE demo_type = 'backup'
""")

if leftover_backups:
    print(f"\nFound {len(leftover_backups)} leftover backup demos (should have been deleted):")
    for demo in leftover_backups:
        print(f"  Demo {demo['id']} (Lead {demo['lead_id']}): {demo['slug']}")

    print(f"\nDeleting leftover backups...")
    db.execute("DELETE FROM demos_plumber WHERE demo_type = 'backup'")
    db.commit()
    print(f"Deleted {len(leftover_backups)} leftover backups")

print("\nDone! Database is clean.")
print("=" * 70)
