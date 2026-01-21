
import sys
import shutil
import logging
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent
sys.path.append(str(project_root))

from websiteseller.database.connection import DatabaseConnection

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("cleanup")

def cleanup():
    db_path = Path("data/websiteseller.db")
    if not db_path.exists():
        logger.error("Database not found!")
        return

    db = DatabaseConnection(db_path)
    db.connect()
    
    # Get business types
    bts = db.fetchall("SELECT name FROM business_types WHERE is_active = 1")
    
    for bt in bts:
        bt_name = bt['name']
        table = f"template_variants_{bt_name}"
        logger.info(f"Checking variants for {bt_name}...")
        
        # Get all variants
        variants = db.fetchall(f"SELECT id, variant_name, folder_path FROM {table}")
        
        deleted_count = 0
        remaining_variants = []
        
        for v in variants:
            # Check if folder exists
            # v['folder_path'] is relative e.g., "plumber/variant_X"
            full_path = project_root / "templates" / v['folder_path']
            
            if not full_path.exists():
                logger.info(f"  Missing: {v['variant_name']} ({full_path}) - Deleting from DB")
                
                # Delete linked demos first to avoid FK errors (if any remain)
                db.execute(f"DELETE FROM demos_{bt_name} WHERE template_variant_id = ?", (v['id'],))
                
                # Delete variant
                db.execute(f"DELETE FROM {table} WHERE id = ?", (v['id'],))
                deleted_count += 1
            else:
                remaining_variants.append(v)
                
        db.commit()
        logger.info(f"  Deleted {deleted_count} missing variants.")
        
        # Re-assign queue positions 1-5 for remaining
        logger.info("  Re-assigning queue positions for remaining variants...")
        # Sort by ID or name? ID is usually creation order.
        remaining_variants.sort(key=lambda x: x['id'])
        
        for i, v in enumerate(remaining_variants):
            new_pos = i + 1
            db.execute(f"UPDATE {table} SET queue_position = ? WHERE id = ?", (new_pos, v['id']))
            logger.info(f"    {v['variant_name']} -> Queue Pos {new_pos}")
            
        db.commit()

    logger.info("Cleanup complete.")

if __name__ == "__main__":
    cleanup()
