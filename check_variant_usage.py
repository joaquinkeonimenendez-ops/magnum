"""Check which variants are actually being used and fix database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("=== CHECKING VARIANT USAGE ===")
result = db.fetchall("""
    SELECT template_variant_id, COUNT(*) as count
    FROM demos_plumber
    WHERE demo_type='primary'
    GROUP BY template_variant_id
""")

print("\nDemos by variant ID:")
for r in result:
    variant = db.fetchone(f"""
        SELECT variant_name, status
        FROM template_variants_plumber
        WHERE id = {r['template_variant_id']}
    """)
    if variant:
        print(f"  ID {r['template_variant_id']}: {variant['variant_name']} ({variant['status']}) - {r['count']} demos")
    else:
        print(f"  ID {r['template_variant_id']}: NOT FOUND - {r['count']} demos")

print("\n=== FILESYSTEM CHECK ===")
templates_dir = Path("templates/plumber")
folders = [d.name for d in sorted(templates_dir.glob("variant_*")) if d.is_dir()]
print(f"Folders on disk: {folders}")

print("\n=== DATABASE FIX ===")
# Delete bogus _retired entries
print("Deleting variant_*_retired entries...")
db.execute("DELETE FROM template_variants_plumber WHERE variant_name LIKE '%_retired'")

# Get all remaining variants
all_variants = db.fetchall("SELECT id, variant_name, status FROM template_variants_plumber ORDER BY id")
print("\nVariants after cleanup:")
for v in all_variants:
    print(f"  ID {v['id']}: {v['variant_name']} - {v['status']}")

# Set all to available (since we don't know which were sold)
print("\nSetting all to available...")
db.execute("UPDATE template_variants_plumber SET status = 'available'")

# Assign queue positions to first 5
print("Assigning queue positions to first 5...")
variants = db.fetchall("SELECT id FROM template_variants_plumber ORDER BY id LIMIT 5")
for i, v in enumerate(variants, 1):
    db.execute(f"UPDATE template_variants_plumber SET queue_position = {i} WHERE id = {v['id']}")

# Clear queue positions for rest
db.execute("UPDATE template_variants_plumber SET queue_position = NULL WHERE id NOT IN (SELECT id FROM template_variants_plumber ORDER BY id LIMIT 5)")

db.commit()

print("\n=== FINAL STATE ===")
result = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY queue_position, id")
available_count = len([v for v in result if v['status'] == 'available'])
print(f"Total variants: {len(result)}")
print(f"Available: {available_count}\n")
for v in result:
    print(f"  ID {v['id']}: {v['variant_name']} - {v['status']}, queue_pos={v['queue_position']}")
