"""Debug character identity resolution"""
import sys, os, tempfile
sys.path.insert(0, r"C:\Users\pravi\manhwa_recap")

from agents.database import get_db_connection, init_schema, upsert_series, upsert_character
from agents.memory import resolve_character_identity

with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
    db_path = f.name

try:
    init_schema(db_path)
    conn = get_db_connection(db_path)
    
    # Create series and character
    series_id = upsert_series(conn, "Test Manga")
    char_id = upsert_character(conn, series_id, "Kai", gender="male", role="protagonist")
    conn.commit()
    
    # Check what's in the database
    print("=== Characters in DB ===")
    for row in conn.execute("SELECT * FROM characters"):
        print(dict(row))
    
    conn.close()
    
    # Test resolve
    result = resolve_character_identity(
        name="Kai",
        vlm_gender="female",
        vlm_role="protagonist",
        db_path=db_path,
        series_id=series_id,
        confidence=0.9
    )
    
    print("\n=== Resolve Result ===")
    for k, v in result.items():
        print(f"  {k}: {v}")

finally:
    os.unlink(db_path)
