"""Fix queue positions - sort by variant name number, not database ID."""
import sys
import re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("=== BEFORE FIX ===")
variants = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY id")
for v in variants:
    print(f"  ID {v['id']}: {v['variant_name']} - {v['status']}, queue_pos={v['queue_position']}")

print("\n=== FIXING QUEUE POSITIONS ===")

# Clear all queue positions
db.execute("UPDATE template_variants_plumber SET queue_position = NULL")

# Get available variants
available_variants = db.fetchall("""
    SELECT id, variant_name FROM template_variants_plumber
    WHERE status = 'available'
""")

# Extract number from variant_name and sort
variants_with_numbers = []
for v in available_variants:
    match = re.search(r'variant_(\d+)', v['variant_name'])
    if match:
        num = int(match.group(1))
        variants_with_numbers.append((num, v['id'], v['variant_name']))

# Sort by variant number
variants_with_numbers.sort(key=lambda x: x[0])

# Assign queue positions to first 5
for i, (num, variant_id, variant_name) in enumerate(variants_with_numbers[:5], 1):
    print(f"  {variant_name} (ID {variant_id}) -> queue_position {i}")
    db.execute("UPDATE template_variants_plumber SET queue_position = ? WHERE id = ?", (i, variant_id))

db.commit()

print("\n=== AFTER FIX ===")
variants = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY queue_position, id")
print("Queue positions 1-5:")
for v in variants:
    if v['queue_position']:
        print(f"  Position {v['queue_position']}: {v['variant_name']} (ID {v['id']})")

print("\nOther available variants (no queue position):")
for v in variants:
    if not v['queue_position'] and v['status'] == 'available':
        print(f"  {v['variant_name']} (ID {v['id']})")

available_count = len([v for v in variants if v['status'] == 'available'])
print(f"\nTotal available variants: {available_count}")
