"""Register variant_11 in the database."""

import sqlite3
from pathlib import Path
from datetime import datetime

db_path = Path(__file__).parent / "data" / "websiteseller.db"
conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row

business_type = "plumber"

# Check if it already exists
cursor = conn.cursor()
cursor.execute(f"SELECT * FROM template_variants_{business_type} WHERE variant_name = 'variant_11'")
existing = cursor.fetchone()

if existing:
    print("\nvariant_11 already exists in database!")
    print(f"  ID: {existing['id']}")
    print(f"  Status: {existing['status']}")
else:
    print("\nRegistering variant_11 in database...")

    # Insert with relative path
    cursor.execute(f"""
        INSERT INTO template_variants_{business_type}
        (variant_name, folder_path, status, created_at)
        VALUES (?, ?, ?, ?)
    """, ('variant_11', 'plumber/variant_11', 'available', datetime.now().isoformat()))

    conn.commit()
    print("  [OK] Registered variant_11")

    # Get the new entry
    cursor.execute(f"SELECT * FROM template_variants_{business_type} WHERE variant_name = 'variant_11'")
    new_entry = cursor.fetchone()

    print(f"\n  ID: {new_entry['id']}")
    print(f"  Folder Path: {new_entry['folder_path']}")
    print(f"  Status: {new_entry['status']}")

# Reassign queue positions
print("\nReassigning queue positions...")

import re

# Clear all queue positions
cursor.execute(f"UPDATE template_variants_{business_type} SET queue_position = NULL")

# Get all available variants
cursor.execute(f"""
    SELECT id, variant_name FROM template_variants_{business_type}
    WHERE status = 'available'
""")
available = cursor.fetchall()

# Extract numbers and sort
variants_with_numbers = []
for v in available:
    match = re.search(r'variant_(\d+)', v['variant_name'])
    if match:
        num = int(match.group(1))
        variants_with_numbers.append((num, v['id'], v['variant_name']))

variants_with_numbers.sort(key=lambda x: x[0])

# Assign positions 1-10
for i, (num, vid, vname) in enumerate(variants_with_numbers[:10], 1):
    cursor.execute(f"UPDATE template_variants_{business_type} SET queue_position = ? WHERE id = ?", (i, vid))
    print(f"  Position {i}: {vname}")

conn.commit()

# Show summary
cursor.execute(f"""
    SELECT COUNT(*) as count FROM template_variants_{business_type}
    WHERE status = 'available'
""")
available_count = cursor.fetchone()['count']

print(f"\n[SUMMARY]")
print(f"  Available variants: {available_count}/10")
print(f"  variant_11 is now registered and in queue!")

conn.close()
