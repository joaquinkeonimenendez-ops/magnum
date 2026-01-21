"""Check ALL variant_11 jobs in the queue (all statuses)."""

import sqlite3
from pathlib import Path

db_path = Path(__file__).parent / "data" / "websiteseller.db"
conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row

cursor = conn.cursor()
cursor.execute("""
    SELECT * FROM variant_generation_queue
    WHERE variant_name = 'variant_11'
    ORDER BY created_at DESC
""")
jobs = cursor.fetchall()

print("\n" + "="*70)
print("ALL VARIANT_11 JOBS")
print("="*70)

if jobs:
    print(f"\nFound {len(jobs)} job(s) for variant_11:\n")
    for job in jobs:
        print(f"  Job ID: {job['id']}")
        print(f"  Status: {job['status']}")
        print(f"  Created: {job['created_at']}")

        # Get column names
        columns = job.keys()
        if 'completed_at' in columns and job['completed_at']:
            print(f"  Completed: {job['completed_at']}")
        if 'error_message' in columns and job['error_message']:
            print(f"  Error: {job['error_message']}")
        print()
else:
    print("\n  No jobs found for variant_11\n")

print("="*70 + "\n")

conn.close()
