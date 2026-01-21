"""
Migration script to set up queue_position for existing variants.

This script:
1. Sets queue_position for existing variants (1, 2, 3, 4, 5...)
2. Sets demo_type='primary' for all existing demos
3. Optionally generates backup demos for leads that only have primaries
"""

import sys
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from websiteseller.database.connection import DatabaseConnection
from websiteseller.database.schema import SchemaManager


def migrate_queue_positions(db: DatabaseConnection):
    """Set queue_position for existing variants based on their ID order."""
    print("Migrating variant queue positions...")

    # Get all business types
    business_types = db.fetchall("SELECT name FROM business_types WHERE is_active = 1")

    for bt in business_types:
        business_type = bt['name']
        table = f"template_variants_{business_type}"

        # Check if table exists
        exists = db.fetchone(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table,)
        )
        if not exists:
            print(f"  Skipping {business_type} - table doesn't exist")
            continue

        # Get variants ordered by ID
        variants = db.fetchall(f"""
            SELECT id FROM {table}
            WHERE status = 'available'
            ORDER BY id ASC
        """)

        if not variants:
            print(f"  {business_type}: No available variants found")
            continue

        # Assign queue positions
        for position, variant in enumerate(variants, start=1):
            db.execute(f"""
                UPDATE {table}
                SET queue_position = ?
                WHERE id = ?
            """, (position, variant['id']))

        db.commit()
        print(f"  {business_type}: Assigned queue positions to {len(variants)} variants")


def migrate_demo_types(db: DatabaseConnection):
    """Set demo_type='primary' for all existing demos."""
    print("\nMigrating demo types...")

    # Get all business types
    business_types = db.fetchall("SELECT name FROM business_types WHERE is_active = 1")

    for bt in business_types:
        business_type = bt['name']
        table = f"demos_{business_type}"

        # Check if table exists
        exists = db.fetchone(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table,)
        )
        if not exists:
            print(f"  Skipping {business_type} - table doesn't exist")
            continue

        # Update all demos to have demo_type='primary' if not already set
        result = db.execute(f"""
            UPDATE {table}
            SET demo_type = 'primary'
            WHERE demo_type IS NULL OR demo_type = ''
        """)

        db.commit()
        count = result.rowcount
        print(f"  {business_type}: Updated {count} demos to demo_type='primary'")


def main():
    """Run migration."""
    print("=" * 60)
    print("Queue System Migration")
    print("=" * 60)
    print()

    # Initialize database
    db = DatabaseConnection()
    schema_manager = SchemaManager(db)

    # Run schema migrations (adds columns if they don't exist)
    print("Running schema migrations...")
    schema_manager.initialize()
    print("Schema migrations complete.\n")

    # Migrate queue positions
    migrate_queue_positions(db)

    # Migrate demo types
    migrate_demo_types(db)

    print()
    print("=" * 60)
    print("Migration complete!")
    print("=" * 60)
    print()
    print("Next steps:")
    print("1. Verify queue positions are set correctly")
    print("2. Run the demo buffer worker to generate backup demos")
    print("3. Test the variant rotation by marking a lead as sold")


if __name__ == "__main__":
    main()
