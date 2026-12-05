"""Test character identity resolution — the boy→woman fix"""
import sys, os, tempfile
sys.path.insert(0, r"C:\Users\pravi\manhwa_recap")

from agents.database import get_db_connection, init_schema, upsert_series, upsert_character
from agents.memory import resolve_character_identity, update_character_in_db


def test_resolve_existing_character():
    """If character exists in DB, use stored gender (not VLM guess)."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        conn = get_db_connection(db_path)
        
        # Create series and character with enough appearances for majority vote
        series_id = upsert_series(conn, "Test Manga")
        upsert_character(conn, series_id, "Kai", gender="male", role="protagonist",
                        appearance_count=5)  # 5 appearances = majority vote
        conn.commit()
        conn.close()
        
        # VLM incorrectly says "woman" — should be overridden by majority vote
        result = resolve_character_identity(
            name="Kai",
            vlm_gender="female",  # Wrong!
            vlm_role="protagonist",
            db_path=db_path,
            series_id=series_id,
            confidence=0.9
        )
        
        assert result["gender"] == "male", f"Expected 'male', got '{result['gender']}'"
        assert result["source"] == "majority_vote", f"Expected 'majority_vote', got '{result['source']}'"
        assert result["conflict_detected"] == True
        assert result["needs_review"] == True
        print("PASS: Existing character identity resolved correctly")
    
    finally:
        os.unlink(db_path)


def test_new_character_uses_vlm():
    """New character should use VLM gender."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        conn = get_db_connection(db_path)
        series_id = upsert_series(conn, "Test Manga")
        conn.close()
        
        # New character — VLM gender should be used
        result = resolve_character_identity(
            name="Luna",
            vlm_gender="female",
            vlm_role="supporting",
            db_path=db_path,
            series_id=series_id,
            confidence=0.85
        )
        
        assert result["gender"] == "female", f"Expected 'female', got '{result['gender']}'"
        assert result["source"] == "vlm", f"Expected 'vlm', got '{result['source']}'"
        assert result["needs_review"] == False
        print("PASS: New character uses VLM gender")
    
    finally:
        os.unlink(db_path)


def test_majority_vote_overrides_vlm():
    """If DB has 3+ appearances, majority vote should override VLM."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        conn = get_db_connection(db_path)
        series_id = upsert_series(conn, "Test Manga")
        
        # Character with 5 appearances in DB as "male"
        upsert_character(conn, series_id, "Bjorn", gender="male", role="antagonist")
        conn.execute("""
            UPDATE characters SET appearance_count = 5 
            WHERE series_id = ? AND name = 'Bjorn'
        """, (series_id,))
        conn.commit()
        conn.close()
        
        # VLM says "woman" — majority vote should override
        result = resolve_character_identity(
            name="Bjorn",
            vlm_gender="female",  # Wrong!
            vlm_role="antagonist",
            db_path=db_path,
            series_id=series_id,
            confidence=0.95
        )
        
        assert result["gender"] == "male", f"Expected 'male', got '{result['gender']}'"
        assert result["source"] == "majority_vote", f"Expected 'majority_vote', got '{result['source']}'"
        assert result["needs_review"] == True
        print("PASS: Majority vote overrides VLM")
    
    finally:
        os.unlink(db_path)


def test_low_confidence_flagged():
    """New character with low confidence should be flagged for review."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        conn = get_db_connection(db_path)
        series_id = upsert_series(conn, "Test Manga")
        conn.close()
        
        result = resolve_character_identity(
            name="Mystery",
            vlm_gender="male",
            vlm_role="unknown",
            db_path=db_path,
            series_id=series_id,
            confidence=0.5  # Low confidence
        )
        
        assert result["needs_review"] == True
        print("PASS: Low confidence character flagged for review")
    
    finally:
        os.unlink(db_path)


def test_update_character_persists():
    """update_character_in_db should persist resolved identity."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        conn = get_db_connection(db_path)
        series_id = upsert_series(conn, "Test Manga")
        conn.commit()  # Commit before closing!
        conn.close()
        
        # Insert new character
        update_character_in_db(
            name="Kai",
            gender="male",
            role="protagonist",
            db_path=db_path,
            series_id=series_id,
            chapter_num=1
        )
        
        # Verify it was inserted
        conn = get_db_connection(db_path)
        char = conn.execute(
            "SELECT * FROM characters WHERE series_id = ? AND name = 'Kai'",
            (series_id,)
        ).fetchone()
        conn.close()
        
        assert char is not None
        assert char["gender"] == "male"
        assert char["role"] == "protagonist"
        assert char["compact_key"] == "Kai[P,m,ch1]"
        print("PASS: Character persisted to database")
    
    finally:
        os.unlink(db_path)


if __name__ == "__main__":
    print("=== Character Identity Resolution Tests ===\n")
    test_resolve_existing_character()
    test_new_character_uses_vlm()
    test_majority_vote_overrides_vlm()
    test_low_confidence_flagged()
    test_update_character_persists()
    print("\n=== All tests passed! ===")
