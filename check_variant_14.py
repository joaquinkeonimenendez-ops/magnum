"""Check variant_14 status - READ ONLY."""

import sqlite3
from pathlib import Path

db_path = Path(__file__).parent / "data" / "websiteseller.db"
conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row

print("\n" + "="*70)
print("VARIANT_14 STATUS (READ ONLY)")
print("="*70)

# Check database
cursor = conn.cursor()
cursor.execute("SELECT * FROM template_variants_plumber WHERE variant_name = 'variant_14'")
db_entry = cursor.fetchone()

print("\nDATABASE:")
if db_entry:
    print(f"  FOUND - variant_14 is registered")
    print(f"    Status: {db_entry['status']}")
    print(f"    Queue Position: {db_entry['queue_position']}")
else:
    print(f"  NOT FOUND - variant_14 not registered yet")

# Check generation queue
cursor.execute("""
    SELECT status, created_at FROM variant_generation_queue
    WHERE variant_name = 'variant_14'
    ORDER BY created_at DESC
    LIMIT 1
""")
queue_job = cursor.fetchone()

print("\nGENERATION QUEUE:")
if queue_job:
    print(f"  Job Status: {queue_job['status']}")
    print(f"  Created: {queue_job['created_at']}")
else:
    print(f"  No job found")

# Check filesystem
templates_dir = Path(__file__).parent / "templates" / "plumber" / "variant_14"
print("\nFILESYSTEM:")
if templates_dir.exists():
    print(f"  Folder EXISTS")
    index_html = templates_dir / "index.html"
    if index_html.exists():
        size = index_html.stat().st_size
        print(f"  index.html: {size:,} bytes")
    else:
        print(f"  index.html: MISSING")
else:
    print(f"  Folder NOT FOUND")

# Summary
print("\nSTATUS:")
if db_entry and db_entry['status'] == 'available':
    print(f"  ✓ FINISHED and READY")
elif queue_job and queue_job['status'] == 'in_progress':
    print(f"  ⏳ STILL GENERATING")
elif queue_job and queue_job['status'] == 'pending':
    print(f"  ⏳ QUEUED (not started)")
elif queue_job and queue_job['status'] == 'completed':
    print(f"  ? COMPLETED but not in database (error?)")
else:
    print(f"  ? UNKNOWN")

print("\n" + "="*70 + "\n")

conn.close()
