#!/usr/bin/env python3
"""Fix variant folder paths in the database to be relative paths."""

import sqlite3
from pathlib import Path

DB_PATH = "data/websiteseller.db"
BUSINESS_TYPE = "plumber"

def main():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    
    # Get all variants
    c.execute(f"SELECT id, variant_name, folder_path FROM template_variants_{BUSINESS_TYPE}")
    variants = c.fetchall()
    
    print(f"Found {len(variants)} variants\n")
    
    fixed = 0
    for v in variants:
        old_path = v['folder_path']
        variant_name = v['variant_name']
        
        # Expected relative path format: "plumber/variant_X"
        expected_path = f"{BUSINESS_TYPE}/{variant_name}"
        
        if old_path != expected_path:
            print(f"  Fixing {variant_name}:")
            print(f"    Old: {old_path}")
            print(f"    New: {expected_path}")
            
            c.execute(f"""
                UPDATE template_variants_{BUSINESS_TYPE}
                SET folder_path = ?
                WHERE id = ?
            """, (expected_path, v['id']))
            fixed += 1
        else:
            print(f"  {variant_name}: OK ({old_path})")
    
    conn.commit()
    conn.close()
    
    print(f"\n✓ Fixed {fixed} variant paths")
    
    # Also clean up the empty demo folders
    output_dir = Path("output/plumber")
    if output_dir.exists():
        empty_folders = [d for d in output_dir.iterdir() if d.is_dir() and not list(d.iterdir())]
        for folder in empty_folders:
            folder.rmdir()
            print(f"  Removed empty folder: {folder.name}")
        if empty_folders:
            print(f"\n✓ Cleaned up {len(empty_folders)} empty demo folders")

if __name__ == "__main__":
    main()
