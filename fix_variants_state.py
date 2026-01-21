"""Fix variant state - remove invalid variants and fix queue positions."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("=== BEFORE FIX ===")
result = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY id")
for v in result:
    print(f"  ID {v['id']}: {v['variant_name']} - status={v['status']}, queue_pos={v['queue_position']}")

# Delete variant_1_retired (shouldn't exist)
print("\n=== DELETING variant_1_retired ===")
db.execute("DELETE FROM template_variants_plumber WHERE variant_name = 'variant_1_retired'")

# Check which variant folders actually exist
print("\n=== CHECKING FILESYSTEM ===")
templates_dir = Path("templates/plumber")
for v_dir in sorted(templates_dir.glob("variant_*")):
    if v_dir.is_dir():
        print(f"  Folder exists: {v_dir.name}")

# Get available variants and assign queue positions
print("\n=== FIXING QUEUE POSITIONS ===")
available = db.fetchall("""
    SELECT id, variant_name FROM template_variants_plumber
    WHERE status = 'available'
    ORDER BY id
""")

for i, v in enumerate(available, 1):
    print(f"  Setting {v['variant_name']} to queue_position {i}")
    db.execute("UPDATE template_variants_plumber SET queue_position = ? WHERE id = ?", (i, v['id']))

db.commit()

print("\n=== AFTER FIX ===")
result = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY queue_position")
for v in result:
    print(f"  ID {v['id']}: {v['variant_name']} - status={v['status']}, queue_pos={v['queue_position']}")

available_count = len([v for v in result if v['status'] == 'available'])
print(f"\nAvailable variants: {available_count}")
