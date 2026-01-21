"""Check variant_11 status in database and filesystem."""

import sqlite3
from pathlib import Path

db_path = Path(__file__).parent / "data" / "websiteseller.db"
conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row

print("\n" + "="*70)
print("VARIANT_11 STATUS CHECK")
print("="*70)

# Check database
cursor = conn.cursor()
cursor.execute("SELECT * FROM template_variants_plumber WHERE variant_name = 'variant_11'")
db_entry = cursor.fetchone()

print("\nDATABASE:")
if db_entry:
    print(f"  [FOUND] variant_11 in database")
    print(f"    ID: {db_entry['id']}")
    print(f"    Status: {db_entry['status']}")
    print(f"    Folder Path: {db_entry['folder_path']}")
    print(f"    Queue Position: {db_entry['queue_position']}")
    print(f"    Times Used: {db_entry['times_used']}")
    print(f"    Created: {db_entry['created_at']}")
else:
    print(f"  [NOT FOUND] variant_11 not in database")

# Check generation queue
cursor.execute("""
    SELECT * FROM variant_generation_queue
    WHERE variant_name = 'variant_11'
    ORDER BY created_at DESC
    LIMIT 1
""")
queue_job = cursor.fetchone()

print("\nGENERATION QUEUE:")
if queue_job:
    print(f"  [FOUND] Job for variant_11")
    print(f"    Status: {queue_job['status']}")
    print(f"    Created: {queue_job['created_at']}")
    if queue_job['completed_at']:
        print(f"    Completed: {queue_job['completed_at']}")
    if queue_job['error_message']:
        print(f"    Error: {queue_job['error_message']}")
else:
    print(f"  [NOT FOUND] No queue entry for variant_11")

# Check filesystem
templates_dir = Path(__file__).parent / "templates" / "plumber" / "variant_11"
print("\nFILESYSTEM:")
if templates_dir.exists():
    print(f"  [FOUND] {templates_dir}")
    index_html = templates_dir / "index.html"
    if index_html.exists():
        size = index_html.stat().st_size
        print(f"    index.html: {size:,} bytes")
    else:
        print(f"    [MISSING] index.html not found")
else:
    print(f"  [NOT FOUND] {templates_dir}")

# Summary
print("\nSUMMARY:")
if db_entry and templates_dir.exists() and (templates_dir / "index.html").exists():
    print(f"  ✓ variant_11 is READY (in database and on filesystem)")
elif queue_job and queue_job['status'] in ('pending', 'in_progress'):
    print(f"  ⏳ variant_11 is GENERATING (status: {queue_job['status']})")
elif queue_job and queue_job['status'] == 'failed':
    print(f"  ✗ variant_11 generation FAILED")
else:
    print(f"  ? variant_11 status UNKNOWN")

print("\n" + "="*70 + "\n")

conn.close()
