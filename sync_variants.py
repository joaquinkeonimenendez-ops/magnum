"""Sync database with actual variant folders on disk."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

# Get folders on disk
templates_dir = Path("templates/plumber")
folders_on_disk = set(d.name for d in templates_dir.glob("variant_*") if d.is_dir())
print("=== FOLDERS ON DISK ===")
for f in sorted(folders_on_disk):
    print(f"  {f}")

# Get variants in database
db_variants = db.fetchall("SELECT id, variant_name, status FROM template_variants_plumber")
print("\n=== VARIANTS IN DATABASE ===")
for v in db_variants:
    exists = v['variant_name'] in folders_on_disk
    print(f"  ID {v['id']}: {v['variant_name']} ({v['status']}) - {'EXISTS' if exists else 'MISSING ON DISK'}")

# Delete database entries that don't have folders
print("\n=== FIXING DATABASE ===")
for v in db_variants:
    if v['variant_name'] not in folders_on_disk:
        # Check if a _retired version exists
        retired_name = f"{v['variant_name']}_retired"
        if retired_name in folders_on_disk:
            print(f"Updating {v['variant_name']} -> {retired_name} with status='retired'")
            db.execute(
                "UPDATE template_variants_plumber SET variant_name = ?, status = 'retired', queue_position = NULL WHERE id = ?",
                (retired_name, v['id'])
            )
        else:
            print(f"Deleting {v['variant_name']} (no folder exists)")
            db.execute("DELETE FROM template_variants_plumber WHERE id = ?", (v['id'],))

db.commit()

print("\n=== AFTER FIX ===")
result = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY id")
available = [v for v in result if v['status'] == 'available']
print(f"Total variants: {len(result)}")
print(f"Available: {len(available)}\n")
for v in result:
    print(f"  ID {v['id']}: {v['variant_name']} - {v['status']}, queue_pos={v['queue_position']}")

# Assign queue positions to available variants
print("\n=== ASSIGNING QUEUE POSITIONS ===")
available_variants = db.fetchall("SELECT id FROM template_variants_plumber WHERE status='available' ORDER BY id")
for i, v in enumerate(available_variants, 1):
    if i <= 5:
        print(f"Setting queue_position={i} for variant ID {v['id']}")
        db.execute("UPDATE template_variants_plumber SET queue_position = ? WHERE id = ?", (i, v['id']))

db.commit()

print("\n=== FINAL STATE ===")
result = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY queue_position, id")
for v in result:
    print(f"  ID {v['id']}: {v['variant_name']} - {v['status']}, queue_pos={v['queue_position']}")
