"""
Weekly Chapter Detection — Automated detection of new chapters + scheduling.

Detects new chapters from manga/manhwa websites and schedules them for processing.
"""
import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import requests

log = logging.getLogger(__name__)

# Try to import user-agent generator
try:
    from fake_useragent import UserAgent
    UA_AVAILABLE = True
except ImportError:
    UA_AVAILABLE = False


def get_session() -> requests.Session:
    """Create a requests session with random user agent."""
    session = requests.Session()
    try:
        if UA_AVAILABLE:
            ua = UserAgent()
            session.headers.update({"User-Agent": ua.random})
        else:
            session.headers.update({
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            })
    except Exception:
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })
    
    session.headers.update({
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    return session


def extract_chapter_number(url: str) -> Optional[int]:
    """Extract chapter number from URL."""
    match = re.search(r'chapter[-/_](\d+)', url.lower())
    return int(match.group(1)) if match else None


def extract_chapter_links(html: str, base_url: str) -> List[Dict]:
    """
    Extract chapter links from HTML page.
    
    Looks for links containing 'chapter' in href.
    Returns list of {"num": int, "url": str}
    """
    chapters = []
    seen_nums = set()
    
    # Find all links with chapter in href
    link_pattern = re.compile(r'href=["\']([^"\']*chapter[-_/]\d+[^"\']*)["\']', re.IGNORECASE)
    
    for match in link_pattern.finditer(html):
        href = match.group(1)
        
        # Make absolute URL
        if href.startswith("//"):
            href = "https:" + href
        elif href.startswith("/"):
            from urllib.parse import urlparse
            parsed = urlparse(base_url)
            href = f"{parsed.scheme}://{parsed.netloc}{href}"
        
        # Extract chapter number
        ch_num = extract_chapter_number(href)
        if ch_num and ch_num not in seen_nums:
            seen_nums.add(ch_num)
            chapters.append({"num": ch_num, "url": href})
    
    # Sort by chapter number
    chapters.sort(key=lambda x: x["num"])
    
    return chapters


def detect_new_chapters(series_url: str, last_known_chapter: int,
                         max_pages: int = 3) -> List[Dict]:
    """
    Detect new chapters from a series page.
    
    Args:
        series_url: URL of the series page (or first chapter URL)
        last_known_chapter: Last chapter number we've processed
        max_pages: Maximum number of pages to scrape for chapter links
    
    Returns:
        List of new chapter dicts: [{"num": int, "url": str}]
    """
    session = get_session()
    all_chapters = []
    
    # Try to scrape the series page for chapter links
    # First, try common patterns for chapter list pages
    base_url = series_url.rsplit('/', 1)[0] if '/' in series_url else series_url
    
    urls_to_try = [
        series_url,  # Original URL
        base_url,     # Parent directory
    ]
    
    for url in urls_to_try:
        try:
            delay = 1.5 + (hash(url) % 100) / 100  # Deterministic delay
            time.sleep(delay)
            resp = session.get(url, timeout=30)
            resp.raise_for_status()
            
            chapters = extract_chapter_links(resp.text, url)
            if chapters:
                all_chapters.extend(chapters)
                log.info(f"Found {len(chapters)} chapters from {url}")
                break
        except Exception as e:
            log.warning(f"Failed to fetch {url}: {e}")
    
    # Deduplicate and sort
    seen = set()
    unique_chapters = []
    for ch in all_chapters:
        if ch["num"] not in seen:
            seen.add(ch["num"])
            unique_chapters.append(ch)
    unique_chapters.sort(key=lambda x: x["num"])
    
    # Filter to only new chapters (after last known)
    new_chapters = [ch for ch in unique_chapters if ch["num"] > last_known_chapter]
    
    log.info(f"Detected {len(new_chapters)} new chapters (after chapter {last_known_chapter})")
    
    return new_chapters


def mark_chapter_detected(db_path: str, series_id: int, chapter_number: int,
                           url: str = None, expected_release: str = None):
    """
    Mark a chapter as detected in the weekly_schedule table.
    
    Args:
        db_path: Path to SQLite database
        series_id: Series ID
        chapter_number: Chapter number
        url: Chapter URL (stored in chapters table)
        expected_release: Expected release date (ISO format)
    """
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    
    try:
        # Insert into weekly_schedule (without url column)
        conn.execute("""
            INSERT OR REPLACE INTO weekly_schedule 
            (series_id, chapter_number, status, created_at)
            VALUES (?, ?, 'detected', CURRENT_TIMESTAMP)
        """, (series_id, chapter_number))
        
        # Also ensure chapter exists in chapters table with URL
        if url:
            conn.execute("""
                INSERT OR IGNORE INTO chapters (series_id, chapter_number, url, status)
                VALUES (?, ?, ?, 'pending')
            """, (series_id, chapter_number, url))
        
        conn.commit()
        log.info(f"Chapter {chapter_number} marked as detected")
    except Exception as e:
        log.warning(f"Failed to mark chapter as detected: {e}")
    finally:
        conn.close()


def get_detected_chapters(db_path: str, series_id: int) -> List[Dict]:
    """
    Get all chapters with status 'detected' (ready for processing).
    
    Returns:
        List of chapter dicts: [{"chapter_number": int, "url": str}]
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    
    rows = conn.execute("""
        SELECT ws.chapter_number, c.url
        FROM weekly_schedule ws
        LEFT JOIN chapters c ON ws.series_id = c.series_id AND ws.chapter_number = c.chapter_number
        WHERE ws.series_id = ? AND ws.status = 'detected'
        ORDER BY ws.chapter_number
    """, (series_id,)).fetchall()
    
    conn.close()
    
    return [dict(row) for row in rows]


def mark_chapter_processed(db_path: str, series_id: int, chapter_number: int):
    """Mark a chapter as processed after successful pipeline completion."""
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    
    try:
        conn.execute("""
            UPDATE weekly_schedule
            SET status = 'processed'
            WHERE series_id = ? AND chapter_number = ? AND status = 'detected'
        """, (series_id, chapter_number))
        conn.commit()
        log.info(f"Chapter {chapter_number} marked as processed")
    except Exception as e:
        log.warning(f"Failed to mark chapter as processed: {e}")
    finally:
        conn.close()


def check_release_schedule(series_name: str) -> Dict:
    """
    Check release schedule for a series.
    
    Returns:
        Dict with schedule info: {"next_expected": str, "frequency": str}
    """
    # This is a placeholder - actual implementation would depend on
    # the specific manga site's release schedule
    return {
        "series": series_name,
        "frequency": "weekly",
        "next_expected": (datetime.now() + timedelta(days=7)).isoformat(),
        "note": "Schedule detection not implemented - using default weekly"
    }


def get_last_known_chapter(db_path: str, series_id: int) -> int:
    """Get the last processed chapter number for a series."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    
    row = conn.execute("""
        SELECT COALESCE(MAX(chapter_number), 0) as last_chapter
        FROM chapters
        WHERE series_id = ? AND status = 'done'
    """, (series_id,)).fetchone()
    
    conn.close()
    
    return row["last_chapter"] if row else 0


def scan_for_new_chapters(db_path: str, series_id: int, 
                           series_url: str) -> List[Dict]:
    """
    Complete workflow: scan for new chapters and mark them as detected.
    
    Args:
        db_path: Path to SQLite database
        series_id: Series ID
        series_url: Series URL to scan
    
    Returns:
        List of newly detected chapters
    """
    # Get last known chapter
    last_known = get_last_known_chapter(db_path, series_id)
    log.info(f"Last known chapter: {last_known}")
    
    # Detect new chapters
    new_chapters = detect_new_chapters(series_url, last_known)
    
    # Mark each as detected
    for ch in new_chapters:
        mark_chapter_detected(db_path, series_id, ch["num"], ch.get("url"))
    
    return new_chapters


# ============================================================
# CLI Entry Point
# ============================================================

if __name__ == "__main__":
    import argparse
    import sys
    
    # Add parent to path for imports
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    
    from agents.database import init_schema
    
    parser = argparse.ArgumentParser(description="Weekly chapter detection")
    parser.add_argument("--series", required=True, help="Series name")
    parser.add_argument("--url", required=True, help="Series URL to scan")
    parser.add_argument("--check", action="store_true", help="Check for new chapters")
    parser.add_argument("--db", default=None, help="Database path")
    args = parser.parse_args()
    
    # Setup logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    
    # Determine DB path
    if args.db:
        db_path = args.db
    else:
        safe_name = re.sub(r'[<>:"/\\|?*]', '_', args.series).strip()
        db_path = os.path.join("workspace", "projects", safe_name, "pipeline.db")
    
    # Ensure database exists
    init_schema(db_path)
    
    # Find or create series
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    
    row = conn.execute(
        "SELECT id FROM series WHERE name = ?", (args.series,)
    ).fetchone()
    
    if not row:
        conn.execute(
            "INSERT INTO series (name, url) VALUES (?, ?)",
            (args.series, args.url)
        )
        conn.commit()
        row = conn.execute(
            "SELECT id FROM series WHERE name = ?", (args.series,)
        ).fetchone()
    
    series_id = row["id"]
    conn.close()
    
    if args.check:
        print(f"Scanning for new chapters of '{args.series}'...")
        new_chapters = scan_for_new_chapters(db_path, series_id, args.url)
        
        if new_chapters:
            print(f"\nFound {len(new_chapters)} new chapters:")
            for ch in new_chapters:
                print(f"  - Chapter {ch['num']}: {ch.get('url', 'N/A')}")
            print(f"\nRun the pipeline to process them:")
            print(f"  python agents/orchestrator.py --url {args.url} --project \"{args.series}\" --resume")
        else:
            print("No new chapters found.")
    else:
        # Default: check for new chapters
        print(f"Scanning for new chapters of '{args.series}'...")
        new_chapters = scan_for_new_chapters(db_path, series_id, args.url)
        
        if new_chapters:
            print(f"Found {len(new_chapters)} new chapters:")
            for ch in new_chapters:
                print(f"  - Chapter {ch['num']}")
        else:
            print("No new chapters found.")
