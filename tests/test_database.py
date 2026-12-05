"""
Unit tests for agents/database.py
Tests schema creation, CRUD operations, foreign key enforcement, and migration.
"""
import os
import sys
import json
import tempfile
import pytest

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.database import (
    get_db_connection,
    init_schema,
    upsert_series,
    upsert_chapter,
    update_chapter_status,
    upsert_character,
    insert_panel,
    upsert_relationship,
    upsert_plot_thread,
    save_script,
    set_memory_state,
    get_memory_state,
    generate_compact_key,
    get_series_stats,
    validate_memory_json,
    merge_duplicate_characters,
    GARBAGE_NAMES,
)


@pytest.fixture
def db_path():
    """Create a temporary database for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    yield path
    os.unlink(path)


@pytest.fixture
def conn(db_path):
    """Create a connection to the test database."""
    conn = get_db_connection(db_path)
    init_schema(db_path)
    yield conn
    conn.close()


class TestConnectionPragmas:
    """Test that critical PRAGMA settings are applied."""
    
    def test_foreign_keys_enabled(self, db_path):
        """PRAGMA foreign_keys must be ON on every connection."""
        conn = get_db_connection(db_path)
        result = conn.execute("PRAGMA foreign_keys").fetchone()
        conn.close()
        assert result[0] == 1, "Foreign keys must be enabled"
    
    def test_wal_mode(self, db_path):
        """Journal mode should be WAL for performance."""
        conn = get_db_connection(db_path)
        result = conn.execute("PRAGMA journal_mode").fetchone()
        conn.close()
        assert result[0] == "wal", "Journal mode should be WAL"
    
    def test_busy_timeout(self, db_path):
        """Busy timeout should be set to 5000ms."""
        conn = get_db_connection(db_path)
        result = conn.execute("PRAGMA busy_timeout").fetchone()
        conn.close()
        assert result[0] == 5000, "Busy timeout should be 5000ms"


class TestSchemaCreation:
    """Test that all tables are created correctly."""
    
    def test_all_tables_exist(self, conn):
        """All expected tables should be created."""
        expected_tables = [
            "series", "chapters", "panels", "characters",
            "character_appearances", "relationships", "plot_threads",
            "scripts", "memory_state", "weekly_schedule", "embeddings"
        ]
        result = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        tables = {row["name"] for row in result}
        
        for table in expected_tables:
            assert table in tables, f"Table '{table}' not found"
    
    def test_indexes_created(self, conn):
        """Performance indexes should be created."""
        result = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'"
        ).fetchall()
        indexes = {row["name"] for row in result}
        
        assert len(indexes) >= 7, f"Expected at least 7 indexes, got {len(indexes)}"


class TestCRUDOperations:
    """Test CRUD operations for all tables."""
    
    def test_upsert_series(self, conn):
        """Should create and retrieve a series."""
        series_id = upsert_series(conn, "Test Manga", "https://example.com")
        assert series_id is not None
        
        # Should return same ID on duplicate
        series_id2 = upsert_series(conn, "Test Manga")
        assert series_id == series_id2
    
    def test_upsert_chapter(self, conn):
        """Should create and retrieve a chapter."""
        series_id = upsert_series(conn, "Test Manga")
        chapter_id = upsert_chapter(conn, series_id, 1, "https://example.com/ch1")
        assert chapter_id is not None
        
        # Should return same ID on duplicate
        chapter_id2 = upsert_chapter(conn, series_id, 1)
        assert chapter_id == chapter_id2
    
    def test_update_chapter_status(self, conn):
        """Should update chapter status."""
        series_id = upsert_series(conn, "Test Manga")
        chapter_id = upsert_chapter(conn, series_id, 1)
        
        update_chapter_status(conn, chapter_id, "scraped")
        result = conn.execute(
            "SELECT status FROM chapters WHERE id = ?", (chapter_id,)
        ).fetchone()
        assert result["status"] == "scraped"
    
    def test_upsert_character(self, conn):
        """Should create and retrieve a character."""
        series_id = upsert_series(conn, "Test Manga")
        char_id = upsert_character(
            conn, series_id, "Kai",
            gender="male", role="protagonist",
            first_appearance_chapter=1
        )
        assert char_id is not None
        
        # Should have compact_key
        result = conn.execute(
            "SELECT compact_key FROM characters WHERE id = ?", (char_id,)
        ).fetchone()
        assert result["compact_key"] is not None
        assert "Kai" in result["compact_key"]
        assert "P" in result["compact_key"]  # protagonist
        assert "m" in result["compact_key"]  # male
    
    def test_insert_panel(self, conn):
        """Should create and retrieve a panel."""
        series_id = upsert_series(conn, "Test Manga")
        chapter_id = upsert_chapter(conn, series_id, 1)
        
        panel_id = insert_panel(
            conn, chapter_id, 1,
            visual_description="Kai standing in arena",
            characters_visible=["Kai", "Bjorn"]
        )
        assert panel_id is not None
        
        # Should store characters_visible as JSON
        result = conn.execute(
            "SELECT characters_visible FROM panels WHERE id = ?", (panel_id,)
        ).fetchone()
        chars = json.loads(result["characters_visible"])
        assert "Kai" in chars
        assert "Bjorn" in chars
    
    def test_upsert_relationship(self, conn):
        """Should create and retrieve a relationship."""
        series_id = upsert_series(conn, "Test Manga")
        upsert_character(conn, series_id, "Kai", gender="male")
        upsert_character(conn, series_id, "Bjorn", gender="male")
        
        rel_id = upsert_relationship(
            conn, series_id, "Kai", "Bjorn",
            "rivalry", strength=8
        )
        assert rel_id is not None
        
        # Should not create self-reference
        rel_id2 = upsert_relationship(
            conn, series_id, "Kai", "Kai",
            "self", strength=10
        )
        assert rel_id2 is None
    
    def test_upsert_plot_thread(self, conn):
        """Should create and retrieve a plot thread."""
        series_id = upsert_series(conn, "Test Manga")
        thread_id = upsert_plot_thread(
            conn, series_id, "arena_arc",
            title="Arena Arc",
            description="Kai enters the fighting arena",
            status="active",
            introduced_chapter=1
        )
        assert thread_id is not None
    
    def test_save_script(self, conn):
        """Should save and retrieve a script."""
        series_id = upsert_series(conn, "Test Manga")
        chapter_id = upsert_chapter(conn, series_id, 1)
        
        script_json = json.dumps({
            "script": [{"panel_id": 1, "narration": "Kai enters the arena"}],
            "chapter_ending_cliffhanger": "To be continued..."
        })
        
        script_id = save_script(conn, chapter_id, script_json, version=1)
        assert script_id is not None
        
        # Should have word_count
        result = conn.execute(
            "SELECT word_count FROM scripts WHERE id = ?", (script_id,)
        ).fetchone()
        assert result["word_count"] > 0
    
    def test_memory_state(self, conn):
        """Should set and get memory state."""
        series_id = upsert_series(conn, "Test Manga")
        
        # String value
        set_memory_state(conn, series_id, "last_cliffhanger", "Kai wins!")
        value = get_memory_state(conn, series_id, "last_cliffhanger")
        assert value == "Kai wins!"
        
        # JSON value
        set_memory_state(conn, series_id, "power_levels", {"Kai": 5})
        value = get_memory_state(conn, series_id, "power_levels")
        assert json.loads(value) == {"Kai": 5}


class TestForeignKeyEnforcement:
    """Test that foreign keys actually work."""
    
    def test_cascade_delete_series(self, conn):
        """Deleting a series should cascade to all related records."""
        series_id = upsert_series(conn, "Test Manga")
        chapter_id = upsert_chapter(conn, series_id, 1)
        upsert_character(conn, series_id, "Kai")
        
        # Delete series
        conn.execute("DELETE FROM series WHERE id = ?", (series_id,))
        conn.commit()
        
        # Verify cascade
        chapters = conn.execute(
            "SELECT COUNT(*) as cnt FROM chapters"
        ).fetchone()["cnt"]
        characters = conn.execute(
            "SELECT COUNT(*) as cnt FROM characters"
        ).fetchone()["cnt"]
        
        assert chapters == 0
        assert characters == 0


class TestUtilityFunctions:
    """Test utility functions."""
    
    def test_generate_compact_key(self):
        """Should generate correct compact key format."""
        key = generate_compact_key("Kai", "protagonist", "male", 1, 50)
        assert key == "Kai[P,m,ch1-50]"
        
        key2 = generate_compact_key("Bjorn", "minor", "unknown", 3, 3)
        assert key2 == "Bjorn[M,u,ch3]"
    
    def test_get_series_stats(self, conn):
        """Should return correct statistics."""
        series_id = upsert_series(conn, "Test Manga")
        upsert_character(conn, series_id, "Kai")
        upsert_character(conn, series_id, "Bjorn")
        chapter_id = upsert_chapter(conn, series_id, 1)
        update_chapter_status(conn, chapter_id, "done")
        
        stats = get_series_stats(conn, series_id)
        assert stats["character_count"] == 2
        assert stats["chapters_by_status"]["done"] == 1


class TestJSONValidation:
    """Test JSON validation for migration."""
    
    def test_valid_memory_json(self):
        """Should pass validation for valid memory.json."""
        mem = {
            "series_title": "Test Manga",
            "total_chapters_processed": 10,
            "character_catalog": {
                "Kai": {"first_appeared_chapter": 1, "gender": "male"}
            }
        }
        is_valid, warnings = validate_memory_json(mem, "Test Manga")
        assert is_valid
    
    def test_missing_required_field(self):
        """Should fail validation for missing required fields."""
        mem = {"series_title": "Test Manga"}
        is_valid, warnings = validate_memory_json(mem, "Test Manga")
        assert not is_valid
        assert any("total_chapters_processed" in w for w in warnings)
    
    def test_garbage_names_detected(self):
        """Should detect garbage character names."""
        mem = {
            "series_title": "Test Manga",
            "total_chapters_processed": 1,
            "character_catalog": {
                "Kai": {"first_appeared_chapter": 1},
                "N/A": {"first_appeared_chapter": 1},
                "The person": {"first_appeared_chapter": 1}
            }
        }
        is_valid, warnings = validate_memory_json(mem, "Test Manga")
        garbage_warnings = [w for w in warnings if "GARBAGE" in w]
        assert len(garbage_warnings) == 2


class TestMergeDuplicates:
    """Test duplicate character merging."""
    
    def test_merge_case_insensitive(self):
        """Should merge 'Kai' and 'kai' keeping highest appearances."""
        catalog = {
            "Kai": {"appearances": 10, "first_appeared_chapter": 1},
            "kai": {"appearances": 5, "first_appeared_chapter": 3}
        }
        merged = merge_duplicate_characters(catalog)
        assert len(merged) == 1
        assert merged["Kai"]["appearances"] == 10
        assert merged["Kai"]["first_appeared_chapter"] == 1
    
    def test_merge_relationships(self):
        """Should merge relationships from duplicate entries."""
        catalog = {
            "Kai": {"appearances": 10, "relationships": {"rival": "Bjorn"}},
            "kai": {"appearances": 5, "relationships": {"friend": "Luna"}}
        }
        merged = merge_duplicate_characters(catalog)
        assert "rival" in merged["Kai"]["relationships"]
        assert "friend" in merged["Kai"]["relationships"]
    
    def test_filter_garbage(self):
        """Should filter out garbage names."""
        catalog = {
            "Kai": {"appearances": 10},
            "N/A": {"appearances": 5},
            "The person": {"appearances": 3}
        }
        merged = merge_duplicate_characters(catalog)
        assert len(merged) == 1
        assert "Kai" in merged


if __name__ == "__main__":
    pytest.main([__file__, "-v"])