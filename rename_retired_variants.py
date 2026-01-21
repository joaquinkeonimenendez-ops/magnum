"""Manually rename retired variants to match the new naming convention."""

import sqlite3
from pathlib import Path
import shutil

db_path = Path(__file__).parent / "data" / "websiteseller.db"
templates_dir = Path(__file__).parent / "templates" / "plumber"

conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row
cursor = conn.cursor()

print("\n" + "="*70)
print("RENAMING RETIRED VARIANTS")
print("="*70)

# Get all retired variants
cursor.execute("""
    SELECT id, variant_name, folder_path, status
    FROM template_variants_plumber
    WHERE status = 'retired' AND variant_name NOT LIKE '%_retired'
""")
retired_variants = cursor.fetchall()

print(f"\nFound {len(retired_variants)} retired variant(s) to rename:\n")

for variant in retired_variants:
    old_variant_name = variant['variant_name']
    old_folder_path = variant['folder_path']

    new_variant_name = f"{old_variant_name}_retired"
    new_folder_path = f"{old_folder_path}_retired"

    print(f"Processing {old_variant_name}:")
    print(f"  Old folder: {old_folder_path}")
    print(f"  New folder: {new_folder_path}")

    # Rename folder on disk
    old_folder = templates_dir / old_variant_name
    new_folder = templates_dir / new_variant_name

    if old_folder.exists():
        try:
            old_folder.rename(new_folder)
            print(f"  [OK] Renamed folder on disk")
        except Exception as e:
            print(f"  [ERROR] Failed to rename folder: {e}")
            continue
    else:
        print(f"  [SKIP] Folder doesn't exist on disk (may already be renamed)")

    # Update database
    cursor.execute("""
        UPDATE template_variants_plumber
        SET variant_name = ?,
            folder_path = ?
        WHERE id = ?
    """, (new_variant_name, new_folder_path, variant['id']))

    print(f"  [OK] Updated database")
    print()

conn.commit()

# Verify
cursor.execute("""
    SELECT variant_name, folder_path, status
    FROM template_variants_plumber
    WHERE status = 'retired'
    ORDER BY variant_name
""")
all_retired = cursor.fetchall()

print(f"\nFINAL STATE - All retired variants:")
for v in all_retired:
    # Check if folder exists
    folder = templates_dir / v['variant_name']
    exists = "[EXISTS]" if folder.exists() else "[MISSING]"
    print(f"  {exists} {v['variant_name']} -> {v['folder_path']}")

print("\n" + "="*70 + "\n")

conn.close()
