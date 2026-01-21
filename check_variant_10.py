"""Check variant_10 in database."""
import sqlite3
from pathlib import Path

db_path = Path(__file__).parent / "data" / "websiteseller.db"
conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row

cursor = conn.cursor()
cursor.execute("SELECT * FROM template_variants_plumber WHERE variant_name = 'variant_10'")
result = cursor.fetchone()

if result:
    print("variant_10 in database:")
    for key in result.keys():
        print(f"  {key}: {result[key]}")
else:
    print("variant_10 NOT in database")

conn.close()
