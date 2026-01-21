"""Unretire variant_1 to test rotation from scratch."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("Unretiring variant_1...")
print("=" * 70)

# Check current state
variant = db.fetchone("""
    SELECT id, variant_name, status, queue_position, retired_at, retired_to_customer
    FROM template_variants_plumber
    WHERE variant_name = 'variant_1'
""")

if not variant:
    print("ERROR: variant_1 not found in database!")
    exit(1)

print(f"Current state:")
print(f"  Name: {variant['variant_name']}")
print(f"  Status: {variant['status']}")
print(f"  Queue Position: {variant['queue_position']}")
print(f"  Retired At: {variant['retired_at']}")
print(f"  Retired To: {variant['retired_to_customer']}")

# Unretire it
print("\nUnretiring...")
db.execute("""
    UPDATE template_variants_plumber
    SET status = 'available',
        retired_at = NULL,
        retired_to_customer = NULL,
        queue_position = NULL
    WHERE variant_name = 'variant_1'
""")
db.commit()

print("Done!")

# Show new state
print("\nNew state:")
print("=" * 70)
variants = db.fetchall("""
    SELECT variant_name, status, queue_position
    FROM template_variants_plumber
    WHERE status = 'available'
    ORDER BY variant_name
""")
for v in variants:
    pos = str(v['queue_position']) if v['queue_position'] else 'NULL'
    print(f"  {v['variant_name']:15s} - {v['status']:10s} - position: {pos}")

print("\n" + "=" * 70)
print("Unretired variant_1!")
print("\nNext steps:")
print("1. Restart the app - queue positions will auto-assign to 1,2,3,4,5")
print("2. You'll have 5/5 variants ready")
print("3. Enter sales mode and test rotation by marking a lead as sold")
