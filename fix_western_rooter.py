"""Fix Western Rooter & Plumbing - generate missing primary demo."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection
from websiteseller.database.repository import (
    LeadRepository, DemoRepository, TemplateVariantRepository,
    PhotoRepository, EnrichedDataRepository
)
from websiteseller.demos.builder import DemoBuilder

db = DatabaseConnection(Path("data/websiteseller.db"))
business_type = "plumber"

# Get lead
lead_repo = LeadRepository(db, business_type)
lead = db.fetchone("SELECT * FROM leads_plumber WHERE business_name LIKE '%Western Rooter%'")
if not lead:
    print("Lead not found!")
    exit(1)

from websiteseller.database.models import Lead
lead_obj = Lead.from_row(lead)

print(f"Found lead: {lead_obj.business_name} (ID: {lead_obj.id})")

# Get photos
photo_repo = PhotoRepository(db, business_type)
photos = photo_repo.get_by_lead(lead_obj.id)
print(f"Photos: {len(photos)}")

# Get enriched data
enriched_repo = EnrichedDataRepository(db, business_type)
enriched = enriched_repo.get_by_lead(lead_obj.id)
print(f"Enriched: {enriched is not None}")

# Get active variant
variant_repo = TemplateVariantRepository(db, business_type)
active_variant = variant_repo.get_active()
if not active_variant:
    print("No active variant!")
    exit(1)

print(f"Active variant: {active_variant.variant_name}")

# Build primary demo
builder = DemoBuilder(
    templates_dir=Path("templates"),
    output_dir=Path("output"),
    demo_base_url="http://localhost:8000/output",
    business_type=business_type
)

print("\nGenerating primary demo...")
try:
    demo = builder.build_demo(lead_obj, active_variant, photos, enriched, demo_type='primary')
    print(f"Demo created: {demo.output_folder}")
    print(f"Local URL: {demo.local_url}")

    # Save to database
    demo_repo = DemoRepository(db, business_type)
    demo_id = demo_repo.create(demo)
    lead_repo.update_demo(lead_obj.id, demo_id, demo.local_url)
    variant_repo.mark_used(active_variant.id)

    print(f"\nSaved to database! Demo ID: {demo_id}")
    print("Done!")

except Exception as e:
    print(f"\nERROR: {e}")
    import traceback
    traceback.print_exc()
