"""Fix variant names in database that still reference _retired folders."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

# Check current state
print("Current variants in database:")
variants = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY queue_position")
for v in variants:
    print(f"  ID {v['id']}: {v['variant_name']} - status={v['status']}, queue_pos={v['queue_position']}")

# Fix variant names that still have _retired suffix
print("\nFixing variant names...")
db.execute("""
    UPDATE template_variants_plumber
    SET variant_name = REPLACE(variant_name, '_retired', '')
    WHERE variant_name LIKE '%_retired'
""")
db.commit()

# Verify fix
print("\nAfter fix:")
variants = db.fetchall("SELECT id, variant_name, status, queue_position FROM template_variants_plumber ORDER BY queue_position")
for v in variants:
    print(f"  ID {v['id']}: {v['variant_name']} - status={v['status']}, queue_pos={v['queue_position']}")

print("\nDone!")
