"""Clean up duplicate and stale variant generation jobs."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("=== BEFORE CLEANUP ===")
queue = db.fetchall("SELECT * FROM variant_generation_queue")
print(f"Total jobs: {len(queue)}")
for job in queue:
    print(f"  ID {job['id']}: {job['variant_name']} - {job['status']}")

# Delete all variant_6 jobs (we'll queue a fresh one)
print("\n=== DELETING ALL VARIANT_6 JOBS ===")
db.execute("DELETE FROM variant_generation_queue WHERE variant_name = 'variant_6'")
db.commit()

print("\n=== AFTER CLEANUP ===")
queue = db.fetchall("SELECT * FROM variant_generation_queue")
print(f"Total jobs: {len(queue)}")
for job in queue:
    print(f"  ID {job['id']}: {job['variant_name']} - {job['status']}")

print("\nDone!")
