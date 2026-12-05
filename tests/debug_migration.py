"""Debug migration results"""
import sys, sqlite3
sys.path.insert(0, r"C:\Users\pravi\manhwa_recap")

db_path = r"C:\Users\pravi\manhwa_recap\workspace\projects\ComicsInfiniteMage059befe1\pipeline.db"

conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row

# Check series
print("=== SERIES ===")
for row in conn.execute("SELECT * FROM series"):
    print(dict(row))

# Check characters
print("\n=== CHARACTERS (first 5) ===")
for row in conn.execute("SELECT id, series_id, name, compact_key FROM characters LIMIT 5"):
    print(dict(row))

# Check count
print("\n=== COUNTS ===")
print(f"Series: {conn.execute('SELECT COUNT(*) FROM series').fetchone()[0]}")
print(f"Characters: {conn.execute('SELECT COUNT(*) FROM characters').fetchone()[0]}")
print(f"Chapters: {conn.execute('SELECT COUNT(*) FROM chapters').fetchone()[0]}")
print(f"Relationships: {conn.execute('SELECT COUNT(*) FROM relationships').fetchone()[0]}")

conn.close()
