"""Clean up incomplete demos to allow regeneration with slug fix."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("Cleaning up demos...")
print("=" * 70)

# Get current count
result = db.fetchone("""
    SELECT
        COUNT(*) as total,
        SUM(CASE WHEN demo_type = 'primary' THEN 1 ELSE 0 END) as primary_count,
        SUM(CASE WHEN demo_type = 'backup' THEN 1 ELSE 0 END) as backup_count
    FROM demos_plumber
""")

print(f"Before: {result['total']} demos ({result['primary_count']} primary, {result['backup_count']} backup)")

# Delete all demos to allow clean regeneration
db.execute("DELETE FROM demos_plumber")
db.commit()

print(f"\nDeleted all demos from database")
print("HTML files on disk will remain (index.html and backup.html)")
print("\nRestart the app and enter sales mode - demos will regenerate with fixed slugs")
print("=" * 70)
