"""Check how many leads have backup demos."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("Backup demo status:")
print("=" * 70)

# Count demos by type
result = db.fetchone("""
    SELECT
        COUNT(*) as total,
        SUM(CASE WHEN demo_type = 'primary' THEN 1 ELSE 0 END) as primary_count,
        SUM(CASE WHEN demo_type = 'backup' THEN 1 ELSE 0 END) as backup_count
    FROM demos_plumber
""")

print(f"Total demos: {result['total']}")
print(f"Primary demos: {result['primary_count']}")
print(f"Backup demos: {result['backup_count']}")

# Check leads with only primary (no backup)
missing_backup = db.fetchall("""
    SELECT d.lead_id, l.business_name
    FROM demos_plumber d
    JOIN leads_plumber l ON d.lead_id = l.id
    WHERE d.demo_type = 'primary'
      AND d.lead_id NOT IN (
          SELECT lead_id FROM demos_plumber WHERE demo_type = 'backup'
      )
    LIMIT 10
""")

print(f"\nLeads with primary but no backup: {len(missing_backup)}")
if missing_backup:
    print("First 10:")
    for lead in missing_backup:
        print(f"  Lead {lead['lead_id']}: {lead['business_name']}")
