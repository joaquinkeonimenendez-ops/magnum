"""Delete variant_6 from database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from websiteseller.database.connection import DatabaseConnection

db = DatabaseConnection(Path("data/websiteseller.db"))

# Check if variant_6 exists
variant = db.fetchone("""
    SELECT id, variant_name FROM template_variants_plumber
    WHERE variant_name = 'variant_6'
""")

if variant:
    print(f"Found variant_6 (ID: {variant['id']})")
    print("Deleting from database...")

    db.execute("""
        DELETE FROM template_variants_plumber
        WHERE variant_name = 'variant_6'
    """)
    db.commit()

    print("✓ Deleted variant_6 from database")
else:
    print("variant_6 not found in database")
