#!/usr/bin/env python3
"""Add debug variant number header to all template variants."""

import re
from pathlib import Path

TEMPLATES_DIR = Path("templates/plumber")

def add_debug_header(variant_folder: Path):
    """Add a debug header showing variant number to the template."""
    variant_name = variant_folder.name
    # Extract number from variant_X
    match = re.search(r'variant_(\d+)', variant_name)
    if not match:
        return
    variant_num = match.group(1)
    
    html_file = variant_folder / "index.html"
    if not html_file.exists():
        print(f"  Skipping {variant_name}: no index.html")
        return
    
    content = html_file.read_text(encoding='utf-8')
    
    # Check if debug header already exists
    if 'DEBUG-VARIANT-HEADER' in content:
        print(f"  {variant_name}: already has debug header")
        return
    
    # Debug header HTML - big red banner at top
    debug_header = f'''<!-- DEBUG-VARIANT-HEADER -->
<div style="position: fixed; top: 0; left: 0; right: 0; z-index: 99999; background: #ff0000; color: white; text-align: center; padding: 10px; font-size: 24px; font-weight: bold; font-family: Arial, sans-serif;">
    VARIANT #{variant_num}
</div>
<!-- END-DEBUG-VARIANT-HEADER -->
'''
    
    # Insert after <body> tag (or <body ...>)
    body_pattern = re.compile(r'(<body[^>]*>)', re.IGNORECASE)
    if body_pattern.search(content):
        new_content = body_pattern.sub(r'\1\n' + debug_header, content, count=1)
        html_file.write_text(new_content, encoding='utf-8')
        print(f"  {variant_name}: added debug header")
    else:
        print(f"  {variant_name}: no <body> tag found!")

def main():
    print("Adding debug headers to variant templates...\n")
    
    variant_folders = sorted([
        d for d in TEMPLATES_DIR.iterdir()
        if d.is_dir() and d.name.startswith("variant_")
    ])
    
    for folder in variant_folders:
        add_debug_header(folder)
    
    print(f"\nDone! Added debug headers to {len(variant_folders)} variants.")

if __name__ == "__main__":
    main()
