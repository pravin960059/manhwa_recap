"""Test weekly chapter detector"""
import sys, os, tempfile
sys.path.insert(0, r"C:\Users\pravi\manhwa_recap")

from agents.database import init_schema, upsert_series
from agents.weekly_detector import (
    extract_chapter_number,
    extract_chapter_links,
    mark_chapter_detected,
    get_detected_chapters,
    mark_chapter_processed,
    get_last_known_chapter,
    scan_for_new_chapters
)


def test_extract_chapter_number():
    """Extract chapter number from URL."""
    assert extract_chapter_number("https://example.com/chapter-50") == 50
    assert extract_chapter_number("https://example.com/chapter_51") == 51
    assert extract_chapter_number("https://example.com/chapter/52") == 52
    assert extract_chapter_number("https://example.com/no-chapter") is None
    print("PASS: extract_chapter_number")


def test_extract_chapter_links():
    """Extract chapter links from HTML."""
    html = '''
    <html>
    <a href="/chapter-1">Chapter 1</a>
    <a href="/chapter-2">Chapter 2</a>
    <a href="/chapter-10">Chapter 10</a>
    <a href="/other-page">Not a chapter</a>
    </html>
    '''
    chapters = extract_chapter_links(html, "https://example.com/manga")
    assert len(chapters) == 3
    assert chapters[0]["num"] == 1
    assert chapters[1]["num"] == 2
    assert chapters[2]["num"] == 10
    print("PASS: extract_chapter_links")


def test_mark_and_get_detected():
    """Mark chapters as detected and retrieve them."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        conn = __import__('sqlite3').connect(db_path)
        conn.execute("INSERT INTO series (name) VALUES ('Test Manga')")
        conn.commit()
        series_id = conn.execute("SELECT id FROM series WHERE name = 'Test Manga'").fetchone()[0]
        conn.close()
        
        # Mark chapters as detected
        mark_chapter_detected(db_path, series_id, 5, "https://example.com/ch5")
        mark_chapter_detected(db_path, series_id, 6, "https://example.com/ch6")
        
        # Get detected chapters
        detected = get_detected_chapters(db_path, series_id)
        assert len(detected) == 2
        assert detected[0]["chapter_number"] == 5
        assert detected[1]["chapter_number"] == 6
        print("PASS: mark and get detected chapters")
    
    finally:
        os.unlink(db_path)


def test_mark_chapter_processed():
    """Mark a chapter as processed."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        conn = __import__('sqlite3').connect(db_path)
        conn.execute("INSERT INTO series (name) VALUES ('Test Manga')")
        conn.commit()
        series_id = conn.execute("SELECT id FROM series WHERE name = 'Test Manga'").fetchone()[0]
        conn.close()
        
        # Mark chapter as detected
        mark_chapter_detected(db_path, series_id, 5)
        
        # Mark as processed
        mark_chapter_processed(db_path, series_id, 5)
        
        # Should no longer be in detected list
        detected = get_detected_chapters(db_path, series_id)
        assert len(detected) == 0
        print("PASS: mark chapter processed")
    
    finally:
        os.unlink(db_path)


def test_get_last_known_chapter():
    """Get last processed chapter number."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        conn = __import__('sqlite3').connect(db_path)
        conn.execute("INSERT INTO series (name) VALUES ('Test Manga')")
        conn.commit()
        series_id = conn.execute("SELECT id FROM series WHERE name = 'Test Manga'").fetchone()[0]
        
        # Insert chapters with different statuses
        conn.execute("INSERT INTO chapters (series_id, chapter_number, status) VALUES (?, 1, 'done')", (series_id,))
        conn.execute("INSERT INTO chapters (series_id, chapter_number, status) VALUES (?, 2, 'done')", (series_id,))
        conn.execute("INSERT INTO chapters (series_id, chapter_number, status) VALUES (?, 3, 'error')", (series_id,))
        conn.commit()
        conn.close()
        
        last = get_last_known_chapter(db_path, series_id)
        assert last == 2  # Only 'done' chapters count
        print("PASS: get last known chapter")
    
    finally:
        os.unlink(db_path)


if __name__ == "__main__":
    print("=== Weekly Detector Tests ===\n")
    test_extract_chapter_number()
    test_extract_chapter_links()
    test_mark_and_get_detected()
    test_mark_chapter_processed()
    test_get_last_known_chapter()
    print("\n=== All tests passed! ===")
