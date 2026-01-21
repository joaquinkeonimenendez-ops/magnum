"""Check current variant generation jobs."""

import sqlite3
from pathlib import Path

db_path = Path(__file__).parent / "data" / "websiteseller.db"
conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row

cursor = conn.cursor()
cursor.execute("""
    SELECT * FROM variant_generation_queue
    WHERE status IN ('pending', 'in_progress')
    ORDER BY created_at DESC
""")
jobs = cursor.fetchall()

print("\n" + "="*70)
print("CURRENT VARIANT GENERATION JOBS")
print("="*70)

if jobs:
    print(f"\nFound {len(jobs)} active job(s):\n")
    for job in jobs:
        print(f"  ID: {job['id']}")
        print(f"  Business Type: {job['business_type']}")
        print(f"  Variant Name: {job['variant_name']}")
        print(f"  Status: {job['status']}")
        print(f"  Created: {job['created_at']}")
        if job['started_at']:
            print(f"  Started: {job['started_at']}")
        if job['error_message']:
            print(f"  Error: {job['error_message']}")
        print()
else:
    print("\n  No active jobs\n")

print("="*70 + "\n")

conn.close()
