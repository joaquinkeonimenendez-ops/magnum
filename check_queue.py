"""Check variant generation queue status."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("=== VARIANT GENERATION QUEUE ===")
queue = db.fetchall("SELECT * FROM variant_generation_queue")
for job in queue:
    print(f"ID {job['id']}: {job['business_type']} - {job['variant_name']} - status={job['status']}")

print(f"\nTotal jobs: {len(queue)}")

print("\n=== SETUP STATUS ===")
setup = db.fetchall("SELECT * FROM setup_status")
for s in setup:
    print(f"{s['business_type']}: completed={s['variants_completed']}, queued={s['variants_queued']}, ready={s['is_ready_for_sales']}")

print("\n=== AVAILABLE VARIANTS ===")
variants = db.fetchall("SELECT * FROM template_variants_plumber WHERE status='available'")
print(f"Plumber: {len(variants)} available variants")
for v in variants:
    print(f"  - {v['variant_name']} (queue_pos: {v['queue_position']})")
