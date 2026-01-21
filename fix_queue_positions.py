"""Fix queue positions after sale."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection
from websiteseller.database.repository import TemplateVariantRepository
from websiteseller.templates.renderer import VariantManager

db = DatabaseConnection(Path("data/websiteseller.db"))
variant_repo = TemplateVariantRepository(db, "plumber")

print("Before fix:")
print("=" * 70)
variants = db.fetchall("""
    SELECT id, variant_name, queue_position, status
    FROM template_variants_plumber
    WHERE status = 'available'
    ORDER BY queue_position
""")
for v in variants:
    print(f"  {v['variant_name']:15s} -> queue_position = {v['queue_position']}")

# Import variant_6 if it exists but isn't in DB
print("\nImporting variant_6 from filesystem...")
templates_dir = Path("templates")
variant_manager = VariantManager(templates_dir, "plumber")
count = variant_manager.ensure_variants_in_db(variant_repo)
if count > 0:
    print(f"  Imported {count} new variant(s)")
else:
    print("  No new variants to import")

# Now fix queue positions - reassign based on variant names
print("\nFixing queue positions based on variant names...")
all_variants = db.fetchall("""
    SELECT id, variant_name
    FROM template_variants_plumber
    WHERE status = 'available'
""")

import re
for variant in all_variants:
    match = re.search(r'variant_(\d+)', variant['variant_name'])
    if match:
        desired_position = int(match.group(1))
        db.execute("""
            UPDATE template_variants_plumber
            SET queue_position = ?
            WHERE id = ?
        """, (desired_position, variant['id']))

db.commit()

print("\nAfter fix:")
print("=" * 70)
variants = db.fetchall("""
    SELECT id, variant_name, queue_position, status
    FROM template_variants_plumber
    WHERE status = 'available'
    ORDER BY queue_position
""")
for v in variants:
    print(f"  {v['variant_name']:15s} -> queue_position = {v['queue_position']}")

print("\nDone! Queue positions fixed.")
