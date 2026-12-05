"""Test pipeline state manager"""
import sys, os, tempfile
sys.path.insert(0, r"C:\Users\pravi\manhwa_recap")

from agents.database import init_schema, upsert_series
from agents.pipeline_state import PipelineStateManager, get_state_manager, STAGE_ORDER


def test_pipeline_state_manager():
    """Test pipeline state tracking and resume logic."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        
        # Create series
        import sqlite3
        conn = sqlite3.connect(db_path)
        conn.execute("INSERT INTO series (name) VALUES ('Test Manga')")
        conn.commit()
        series_id = conn.execute("SELECT id FROM series WHERE name = 'Test Manga'").fetchone()[0]
        conn.close()
        
        # Create state manager
        sm = PipelineStateManager(db_path, series_id)
        
        # Test 1: Ensure chapter exists
        chapter_id = sm.ensure_chapter_exists(1, "https://example.com/ch1")
        assert chapter_id is not None
        print("PASS: ensure_chapter_exists")
        
        # Test 2: Get status (should be 'pending')
        status = sm.get_chapter_status(1)
        assert status == "pending", f"Expected 'pending', got '{status}'"
        print("PASS: get_chapter_status (pending)")
        
        # Test 3: Update status through stages
        # Note: pipeline stages are mapped to valid database statuses
        stages = [
            ("scraping", "pending"),      # "scraping" maps to "pending"
            ("scraped", "scraped"),
            ("extracting", "scraped"),    # "extracting" maps to "scraped"
            ("extracted", "extracted"),
            ("thinking", "extracted"),    # "thinking" maps to "extracted"
            ("thought", "thought"),
            ("scriptwriting", "thought"), # "scriptwriting" maps to "thought"
            ("scripted", "scripted"),
            ("voicing", "scripted"),      # "voicing" maps to "scripted"
            ("voiced", "voiced"),
            ("subtitling", "voiced"),     # "subtitling" maps to "voiced"
            ("subtitled", "subtitled"),
            ("compiling", "subtitled"),   # "compiling" maps to "subtitled"
            ("compiled", "compiled"),
            ("thumbnail", "compiled"),    # "thumbnail" maps to "compiled"
            ("done", "done"),
        ]
        for stage, expected_db_status in stages:
            sm.update_chapter_status(1, stage)
            status = sm.get_chapter_status(1)
            assert status == expected_db_status, f"Stage '{stage}': expected '{expected_db_status}', got '{status}'"
        print("PASS: update_chapter_status through all stages")
        
        # Test 4: Resume point for completed chapter
        resume = sm.get_resume_point(1)
        assert resume == "done", f"Expected 'done', got '{resume}'"
        print("PASS: get_resume_point (done)")
        
        # Test 5: Resume point for new chapter
        resume = sm.get_resume_point(99)
        assert resume == "scraping", f"Expected 'scraping', got '{resume}'"
        print("PASS: get_resume_point (new chapter)")
        
        # Test 6: Resume point for failed chapter
        sm.update_chapter_status(2, "thinking")
        sm.update_chapter_status(2, "failed", "Thinking failed")
        resume = sm.get_resume_point(2)
        assert resume == "scraping", f"Expected 'scraping', got '{resume}'"
        print("PASS: get_resume_point (failed)")
        
        sm.close()
        print("\n=== All pipeline state tests passed! ===")
    
    finally:
        os.unlink(db_path)


if __name__ == "__main__":
    test_pipeline_state_manager()
