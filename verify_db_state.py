
import sys
import sqlite3
import logging
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent
sys.path.append(str(project_root))

from websiteseller.database.connection import DatabaseConnection

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("verification")

def verify():
    # Connect
    db_path = Path("data/websiteseller.db")
    if not db_path.exists():
        logger.error("Database not found!")
        return

    db = DatabaseConnection(db_path)
    db.connect()
    
    logger.info("Verifying Business Types...")
    bts = db.fetchall("SELECT name FROM business_types WHERE is_active = 1")
    
    for bt in bts:
        name = bt['name']
        logger.info(f"Checking business type: {name}")
        
        # Check variants
        variants = db.fetchall(f"SELECT id, variant_name, status, queue_position FROM template_variants_{name} ORDER BY queue_position")
        logger.info(f"  Found {len(variants)} variants")
        for v in variants:
            logger.info(f"    - ID {v['id']}: {v['variant_name']} | Status: {v['status']} | Queue Pos: {v['queue_position']}")
            
        # Check active/next
        active = next((v for v in variants if v['queue_position'] == 1), None)
        next_v = next((v for v in variants if v['queue_position'] == 2), None)
        
        if active:
            logger.info(f"  [OK] Active variant found: {active['variant_name']}")
        else:
            logger.warning("  [FAIL] No active variant (pos 1) found!")
            
        if next_v:
            logger.info(f"  [OK] Next variant found: {next_v['variant_name']}")
        else:
            logger.warning("  [FAIL] No next variant (pos 2) found!")
            
        # Check demos table columns
        try:
            demos = db.fetchall(f"SELECT demo_type FROM demos_{name} LIMIT 1")
            logger.info("  [OK] 'demo_type' column exists in demos table.")
        except Exception as e:
            logger.error(f"  [FAIL] demos table check failed: {e}")

    logger.info("Verification complete.")

if __name__ == "__main__":
    verify()
