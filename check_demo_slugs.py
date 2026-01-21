"""Check for duplicate slugs that might cause UNIQUE constraint errors."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

print("Checking for duplicate slugs...")
print("=" * 70)

# Find duplicate slugs
duplicates = db.fetchall("""
    SELECT slug, COUNT(*) as count
    FROM demos_plumber
    GROUP BY slug
    HAVING COUNT(*) > 1
""")

if duplicates:
    print(f"Found {len(duplicates)} duplicate slugs:")
    for dup in duplicates:
        print(f"  Slug: {dup['slug']} - {dup['count']} demos")

        # Show the demos
        demos = db.fetchall("""
            SELECT id, lead_id, demo_type, template_variant_id
            FROM demos_plumber
            WHERE slug = ?
        """, (dup['slug'],))
        for d in demos:
            print(f"    ID: {d['id']} | Lead: {d['lead_id']} | Type: {d['demo_type']} | Variant: {d['template_variant_id']}")
else:
    print("No duplicate slugs found")

# Check how many demos we have vs how many backup.html files exist
print("\nDemo counts:")
print("=" * 70)
result = db.fetchone("""
    SELECT
        COUNT(*) as total,
        SUM(CASE WHEN demo_type = 'primary' THEN 1 ELSE 0 END) as primary_count,
        SUM(CASE WHEN demo_type = 'backup' THEN 1 ELSE 0 END) as backup_count
    FROM demos_plumber
""")
print(f"Database: {result['total']} total ({result['primary_count']} primary, {result['backup_count']} backup)")

# Count backup.html files on disk
from pathlib import Path
output_dir = Path("output/plumber")
if output_dir.exists():
    backup_files = list(output_dir.glob("*/backup.html"))
    print(f"Disk: {len(backup_files)} backup.html files found")
    print(f"\nMismatch: {len(backup_files)} files on disk but {result['backup_count']} in database")
