"""Test migration against real memory.json"""
import sys
sys.path.insert(0, r"C:\Users\pravi\manhwa_recap")
from agents.database import (
    migrate_json_to_sqlite, verify_migration, 
    get_db_connection, get_series_stats
)

db_path = r"C:\Users\pravi\manhwa_recap\workspace\projects\ComicsInfiniteMage059befe1\pipeline.db"
series_name = "ComicsInfiniteMage059befe1"

print("=== MIGRATION ===")
result = migrate_json_to_sqlite(series_name, db_path)
print(f"Migration: {'SUCCESS' if result['success'] else 'FAILED'}")
print(f"Warnings: {result['warnings']}")
print(f"Errors: {result['errors']}")
print(f"Stats: {result['stats']}")

if result["success"]:
    print("\n=== VERIFICATION ===")
    memory_path = f"C:\\Users\\pravi\\manhwa_recap\\workspace\\projects\\{series_name}\\memory.json"
    verify_migration(db_path, memory_path)
    
    print("\n=== STATS ===")
    conn = get_db_connection(db_path)
    # Find the actual series_id
    row = conn.execute("SELECT id FROM series WHERE name = ?", (series_name,)).fetchone()
    if row:
        stats = get_series_stats(conn, row["id"])
        for k, v in stats.items():
            print(f"  {k}: {v}")
    conn.close()
