"""Quick script to check variant status."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("Variants in database:")
print("=" * 70)
variants = db.fetchall("""
    SELECT id, variant_name, queue_position, status
    FROM template_variants_plumber
    ORDER BY queue_position NULLS LAST, id
""")

for v in variants:
    pos = str(v['queue_position']) if v['queue_position'] is not None else 'NULL'
    print(f"ID: {v['id']:3d} | Name: {v['variant_name']:25s} | Pos: {pos:4s} | Status: {v['status']}")

print("\nVariant generation queue:")
print("=" * 70)
queue = db.fetchall("""
    SELECT id, variant_name, status
    FROM variant_generation_queue
    WHERE business_type = 'plumber'
    ORDER BY id DESC
    LIMIT 10
""")

for q in queue:
    print(f"ID: {q['id']:3d} | Name: {q['variant_name']:25s} | Status: {q['status']}")
