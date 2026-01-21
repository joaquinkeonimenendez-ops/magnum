"""Fix all variant database issues."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("=== BEFORE FIX ===")
variants = db.fetchall("SELECT id, variant_name, status, folder_path FROM template_variants_plumber ORDER BY id")
for v in variants:
    print(f"  ID {v['id']}: {v['variant_name']} - {v['status']}, folder={v['folder_path']}")

print("\n=== FIXING ISSUES ===")

# Fix 1: Remove _retired from variant_name and set all to available (since folders were renamed)
print("Removing _retired suffix from variant_name and setting all to available...")
db.execute("""
    UPDATE template_variants_plumber
    SET variant_name = REPLACE(variant_name, '_retired', ''),
        status = 'available'
""")

# Fix 2: Fix folder_path for variant_7 and variant_8 (remove 'templates/' prefix)
print("Fixing folder_path for variant_7 and variant_8...")
db.execute("""
    UPDATE template_variants_plumber
    SET folder_path = REPLACE(folder_path, 'templates/', '')
    WHERE folder_path LIKE 'templates/%'
""")

db.commit()

print("\n=== AFTER FIX ===")
variants = db.fetchall("SELECT id, variant_name, status, folder_path FROM template_variants_plumber ORDER BY id")
for v in variants:
    print(f"  ID {v['id']}: {v['variant_name']} - {v['status']}, folder={v['folder_path']}")

# Assign queue positions to first 5
print("\n=== ASSIGNING QUEUE POSITIONS ===")
db.execute("UPDATE template_variants_plumber SET queue_position = NULL")
variants = db.fetchall("SELECT id FROM template_variants_plumber WHERE status='available' ORDER BY id LIMIT 5")
for i, v in enumerate(variants, 1):
    print(f"Setting variant ID {v['id']} to queue_position {i}")
    db.execute("UPDATE template_variants_plumber SET queue_position = ? WHERE id = ?", (i, v['id']))

db.commit()

print("\n=== FINAL STATE ===")
variants = db.fetchall("SELECT id, variant_name, status, queue_position, folder_path FROM template_variants_plumber ORDER BY queue_position, id")
available = [v for v in variants if v['status'] == 'available']
print(f"Total variants: {len(variants)}")
print(f"Available: {len(available)}\n")
for v in variants:
    print(f"  ID {v['id']}: {v['variant_name']} - {v['status']}, queue_pos={v['queue_position']}, folder={v['folder_path']}")

print(f"\n✓ All variants are now available with correct paths!")
