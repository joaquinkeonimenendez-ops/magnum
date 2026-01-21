"""Fix variant_10 folder_path to be relative instead of absolute."""
import sqlite3
from pathlib import Path

db_path = Path(__file__).parent / "data" / "websiteseller.db"
conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row

# Check current state
cursor = conn.cursor()
cursor.execute("SELECT id, variant_name, folder_path FROM template_variants_plumber WHERE variant_name = 'variant_10'")
result = cursor.fetchone()

if result:
    print("BEFORE:")
    print(f"  ID: {result['id']}")
    print(f"  variant_name: {result['variant_name']}")
    print(f"  folder_path: {result['folder_path']}")

    # Fix to relative path
    cursor.execute("""
        UPDATE template_variants_plumber
        SET folder_path = 'plumber/variant_10'
        WHERE variant_name = 'variant_10'
    """)
    conn.commit()

    # Verify
    cursor.execute("SELECT id, variant_name, folder_path FROM template_variants_plumber WHERE variant_name = 'variant_10'")
    result = cursor.fetchone()

    print("\nAFTER:")
    print(f"  ID: {result['id']}")
    print(f"  variant_name: {result['variant_name']}")
    print(f"  folder_path: {result['folder_path']}")
    print("\n✓ Fixed!")
else:
    print("variant_10 not found in database")

conn.close()
