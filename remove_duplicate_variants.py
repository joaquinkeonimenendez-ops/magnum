"""Remove duplicate variant entries from database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("Current variants:")
variants = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY queue_position")
for v in variants:
    print(f"  ID {v['id']}: {v['variant_name']} - status={v['status']}, queue_pos={v['queue_position']}")

# Delete the duplicate entries (IDs 22 and 23 - the old retired ones)
print("\nDeleting duplicate entries (IDs 22, 23)...")
db.execute("DELETE FROM template_variants_plumber WHERE id IN (22, 23)")
db.commit()

# Re-assign queue positions to be 1-5 in order
print("Re-assigning queue positions...")
remaining = db.fetchall("SELECT id, variant_name FROM template_variants_plumber ORDER BY id")
for i, variant in enumerate(remaining, 1):
    db.execute(f"UPDATE template_variants_plumber SET queue_position = ? WHERE id = ?", (i, variant['id']))
db.commit()

print("\nAfter cleanup:")
variants = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY queue_position")
for v in variants:
    print(f"  ID {v['id']}: {v['variant_name']} - status={v['status']}, queue_pos={v['queue_position']}")

print("\nDone! Now we have 5 unique variants in positions 1-5.")
