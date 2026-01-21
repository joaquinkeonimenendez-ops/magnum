
import sys
import sqlite3
import logging
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent
sys.path.append(str(project_root))

from websiteseller.database.connection import DatabaseConnection
from websiteseller.database.schema import SchemaManager

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("migration")

def migrate():
    # 1. Initialize DB and apply schema changes (add columns)
    logger.info("Connecting to database...")
    db_path = Path("data/websiteseller.db")
    db = DatabaseConnection(db_path)
    db.connect()
    
    logger.info("Applying schema migrations...")
    schema = SchemaManager(db)
    schema.initialize()  # This runs _migrate_template_variants
    
    # 2. Populate queue_position for existing variants
    logger.info("Populating queue positions...")
    
    # Get all business types
    business_types = db.fetchall("SELECT name FROM business_types WHERE is_active = 1")
    
    for bt in business_types:
        bt_name = bt['name']
        table = f"template_variants_{bt_name}"
        
        # Get all variants ordered by ID
        variants = db.fetchall(f"SELECT id, variant_name FROM {table} ORDER BY id")
        
        logger.info(f"  Business Type: {bt_name} ({len(variants)} variants)")
        
        for i, variant in enumerate(variants):
            queue_pos = i + 1
            variant_id = variant['id']
            # Update queue_position
            db.execute(
                f"UPDATE {table} SET queue_position = ? WHERE id = ?",
                (queue_pos, variant_id)
            )
            # logger.info(f"    Variant {variant['variant_name']} -> queue_pos {queue_pos}")
            
        db.commit()

        # Update existing demos to be 'primary' (schema default does this for new rows, 
        # but existing rows might need it if not covered by default or if we want to be explicit)
        demo_table = f"demos_{bt_name}"
        logger.info(f"  Setting default demo_type='primary' for {demo_table}...")
        try:
             # This update is technically redundant if the column was added with DEFAULT 'primary' 
             # AND SQLite respects that for existing rows (it does).
             # But let's run it to be safe.
             db.execute(f"UPDATE {demo_table} SET demo_type = 'primary' WHERE demo_type IS NULL")
             db.commit()
        except Exception as e:
            logger.warning(f"  Could not update demos: {e}")

    logger.info("Migration complete!")
    db.close()

if __name__ == "__main__":
    migrate()
