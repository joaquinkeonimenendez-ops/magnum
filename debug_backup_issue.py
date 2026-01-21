"""Debug why backups aren't being found."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

# Check one of the "missing backup" leads
lead_id = 30344

print(f"Checking lead {lead_id}:")
print("=" * 70)

# Get all demos for this lead
demos = db.fetchall("""
    SELECT id, template_variant_id, demo_type, slug, status
    FROM demos_plumber
    WHERE lead_id = ?
""", (lead_id,))

print(f"\nDemos for lead {lead_id}:")
for d in demos:
    print(f"  ID: {d['id']} | Variant: {d['template_variant_id']} | Type: {d['demo_type']} | Slug: {d['slug']} | Status: {d['status']}")

if not demos:
    print("  No demos found!")

# Check which variant was just sold (retired)
print("\nRetired variants:")
retired = db.fetchall("""
    SELECT id, variant_name, retired_at, retired_to_customer
    FROM template_variants_plumber
    WHERE status = 'retired'
""")
for r in retired:
    print(f"  ID: {r['id']} | Name: {r['variant_name']} | Retired to: {r['retired_to_customer']}")

# Check files on disk
print(f"\nChecking disk for lead {lead_id}:")
lead = db.fetchone("SELECT business_name, city FROM leads_plumber WHERE id = ?", (lead_id,))
if lead:
    # Try to guess the slug
    from websiteseller.demos.slug_generator import generate_slug
    slug = generate_slug(lead['business_name'], lead['city'])
    folder = Path(f"output/plumber/{slug}")
    print(f"  Expected folder: {folder}")
    if folder.exists():
        files = list(folder.iterdir())
        print(f"  Files: {[f.name for f in files]}")
    else:
        print(f"  Folder doesn't exist!")
