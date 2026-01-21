"""Clean up old variant queue data and setup status."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("Cleaning up old data...")
print("=" * 70)

# 1. Delete all failed queue jobs (the old variant_6-20 attempts)
print("\n1. Deleting failed variant generation jobs...")
result = db.execute("""
    DELETE FROM variant_generation_queue
    WHERE business_type = 'plumber' AND status = 'failed'
""")
db.commit()
print(f"   Deleted {result.rowcount} failed jobs")

# 2. Reset setup status to reflect current reality
print("\n2. Updating setup status...")
db.execute("""
    UPDATE business_type_setup_status
    SET variants_queued = 0,
        variants_completed = 4,
        is_ready_for_sales = 0
    WHERE business_type = 'plumber'
""")
db.commit()
print("   Updated setup status: 4 completed, not ready yet (need 5)")

# 3. Show current state
print("\n3. Current variant state:")
print("=" * 70)
variants = db.fetchall("""
    SELECT variant_name, status, queue_position
    FROM template_variants_plumber
    ORDER BY id
""")
for v in variants:
    pos = str(v['queue_position']) if v['queue_position'] else 'NULL'
    print(f"   {v['variant_name']:15s} - {v['status']:10s} - position: {pos}")

print("\n4. Pending queue jobs:")
print("=" * 70)
queue = db.fetchall("""
    SELECT id, variant_name, status
    FROM variant_generation_queue
    WHERE business_type = 'plumber' AND status != 'completed'
""")
if queue:
    for q in queue:
        print(f"   ID {q['id']}: {q['variant_name']} - {q['status']}")
else:
    print("   None")

print("\n" + "=" * 70)
print("Cleanup complete!")
print("\nNext steps:")
print("1. Generate 1 more variant (variant_6) to get to 5 total")
print("2. Restart the app to fix queue positions")
