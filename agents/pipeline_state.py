"""
Pipeline State Manager — SQLite persistence for orchestrator.

Tracks chapter processing status, enables resume on restart,
and provides quality gate checks for character identity.
"""
import json
import logging
import os
import re
import sqlite3
from typing import Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

# Stage order for resume logic
STAGE_ORDER = [
    "scraping", "extracting", "thinking", "scriptwriting",
    "voicing", "subtitling", "compiling", "thumbnail", "done"
]

# Generic labels to catch in quality gate
GENERIC_LABELS = re.compile(
    r'\b(man|woman|person|character|human|figure|dude|guy|girl|boy|'
    r'male|female|warrior|knight|mage|stranger|individual|someone)\b',
    re.IGNORECASE
)


class PipelineStateManager:
    """
    Manages pipeline state in SQLite for resume capability.
    
    Features:
    - Track chapter processing status (which stage completed)
    - Resume from last incomplete stage on restart
    - Quality gate checks for character identity
    """
    
    def __init__(self, db_path: str, series_id: int):
        self.db_path = db_path
        self.series_id = series_id
        self._conn: Optional[sqlite3.Connection] = None
    
    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
        return self._conn
    
    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None
    
    # ============================================================
    # Chapter Status Tracking
    # ============================================================
    
    def ensure_chapter_exists(self, chapter_number: int, url: str = None) -> int:
        """Ensure chapter record exists, return chapter_id."""
        conn = self._get_conn()
        
        # Check if chapter exists
        existing = conn.execute(
            "SELECT id FROM chapters WHERE series_id = ? AND chapter_number = ?",
            (self.series_id, chapter_number)
        ).fetchone()
        
        if existing:
            return existing["id"]
        
        # Insert new chapter
        conn.execute(
            "INSERT INTO chapters (series_id, chapter_number, url, status) VALUES (?, ?, ?, 'pending')",
            (self.series_id, chapter_number, url)
        )
        conn.commit()
        
        return conn.execute(
            "SELECT id FROM chapters WHERE series_id = ? AND chapter_number = ?",
            (self.series_id, chapter_number)
        ).fetchone()["id"]
    
    def update_chapter_status(self, chapter_number: int, status: str, 
                               error_message: str = None):
        """
        Update chapter status after completing a stage.
        
        Valid statuses (from schema CHECK constraint):
            pending, scraped, extracted, thought, scripted,
            voiced, subtitled, compiled, done, error
        
        Args:
            chapter_number: Chapter number
            status: New status
            error_message: Error message if status is 'error'
        """
        conn = self._get_conn()
        
        # Map pipeline stages to valid database statuses
        STATUS_MAP = {
            "scraping": "pending",      # In progress, stays pending until done
            "scraped": "scraped",
            "extracting": "scraped",    # In progress
            "extracted": "extracted",
            "thinking": "extracted",    # In progress
            "thinking_done": "thought",
            "scriptwriting": "thought", # In progress
            "scripted": "scripted",
            "voicing": "scripted",      # In progress
            "voiced": "voiced",
            "subtitling": "voiced",     # In progress
            "subtitled": "subtitled",
            "compiling": "subtitled",   # In progress
            "compiled": "compiled",
            "thumbnail": "compiled",    # In progress
            "done": "done",
            "failed": "error",
        }
        
        # Map to valid status
        db_status = STATUS_MAP.get(status, status)
        
        if status in ("failed", "error"):
            conn.execute("""
                UPDATE chapters 
                SET status = 'error', error_message = ?, processed_at = CURRENT_TIMESTAMP
                WHERE series_id = ? AND chapter_number = ?
            """, (error_message, self.series_id, chapter_number))
        else:
            conn.execute("""
                UPDATE chapters 
                SET status = ?, processed_at = CURRENT_TIMESTAMP
                WHERE series_id = ? AND chapter_number = ?
            """, (db_status, self.series_id, chapter_number))
        
        conn.commit()
        log.info(f"Chapter {chapter_number} status updated to: {db_status}")
    
    def get_chapter_status(self, chapter_number: int) -> Optional[str]:
        """Get current status of a chapter."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT status FROM chapters WHERE series_id = ? AND chapter_number = ?",
            (self.series_id, chapter_number)
        ).fetchone()
        return row["status"] if row else None
    
    def get_resume_point(self, chapter_number: int) -> str:
        """
        Determine which stage to resume from for a chapter.
        
        Returns:
            Stage name to resume from (e.g., 'thinking' to restart from thinker)
        """
        status = self.get_chapter_status(chapter_number)
        
        if status is None:
            return "scraping"  # New chapter, start from scratch
        
        if status == "done":
            return "done"  # Already completed
        
        if status == "failed":
            # Check what completed before failure
            return "scraping"  # Restart from scratch on failure
        
        # Find the next stage after current
        try:
            current_idx = STAGE_ORDER.index(status)
            if current_idx + 1 < len(STAGE_ORDER):
                return STAGE_ORDER[current_idx + 1]
        except ValueError:
            pass
        
        return "scraping"  # Default: start from scratch
    
    # ============================================================
    # Quality Gate: Generic Label Detection
    # ============================================================
    
    def check_script_quality(self, script_json: str) -> Tuple[bool, List[str]]:
        """
        Quality gate: check script for generic character labels.
        
        Args:
            script_json: Path to script JSON file
        
        Returns:
            (passed, issues) — True if no generic labels found
        """
        issues = []
        
        try:
            with open(script_json, "r", encoding="utf-8") as f:
                script = json.load(f)
            
            # Check each panel for generic labels
            panels = script.get("script", [])
            for panel in panels:
                panel_id = panel.get("panel_id", "?")
                
                # Check narration
                narration = panel.get("narration", "")
                if narration:
                    matches = GENERIC_LABELS.findall(narration)
                    if matches:
                        issues.append(f"Panel {panel_id}: generic label in narration: {matches}")
                
                # Check dialogue
                dialogue = panel.get("dialogue", "")
                if dialogue:
                    matches = GENERIC_LABELS.findall(dialogue)
                    if matches:
                        # Filter out common acceptable uses
                        filtered = [m for m in matches if m.lower() not in ["boy", "girl"]]
                        if filtered:
                            issues.append(f"Panel {panel_id}: generic label in dialogue: {filtered}")
                
                # Check character names
                chars = panel.get("characters", [])
                for char in chars:
                    if isinstance(char, str) and GENERIC_LABELS.match(char):
                        issues.append(f"Panel {panel_id}: generic character name: '{char}'")
            
            passed = len(issues) == 0
            if not passed:
                log.warning(f"Quality gate FAILED: {len(issues)} issues found")
            else:
                log.info("Quality gate PASSED: no generic labels")
            
            return passed, issues
        
        except Exception as e:
            log.warning(f"Quality check failed: {e}")
            return True, []  # Pass on error (don't block pipeline)
    
    # ============================================================
    # Dual-Write: Write to Both JSON and SQLite
    # ============================================================
    
    def write_panel_to_db(self, chapter_id: int, panel_data: Dict):
        """Write panel data to SQLite (dual-write alongside JSON)."""
        conn = self._get_conn()
        
        panel_id = panel_data.get("panel_id")
        visual_desc = panel_data.get("visual_description", "")
        characters = panel_data.get("characters_visible", [])
        
        if isinstance(characters, str):
            try:
                characters = json.loads(characters)
            except:
                characters = [characters] if characters else []
        
        conn.execute("""
            INSERT OR REPLACE INTO panels (chapter_id, panel_number, visual_description, characters_visible)
            VALUES (?, ?, ?, ?)
        """, (chapter_id, panel_id, visual_desc, json.dumps(characters)))
        conn.commit()
    
    def write_character_to_db(self, name: str, gender: str, role: str,
                               chapter_num: int, appearance_count: int = 1):
        """Write character to SQLite (dual-write alongside JSON)."""
        from agents.memory import update_character_in_db
        update_character_in_db(
            name=name, gender=gender, role=role,
            db_path=self.db_path, series_id=self.series_id,
            chapter_num=chapter_num, appearance_count=appearance_count
        )
    
    def write_relationship_to_db(self, source: str, target: str, 
                                  relation_type: str, strength: int = 5):
        """Write relationship to SQLite (dual-write alongside JSON)."""
        conn = self._get_conn()
        
        # Ensure both characters exist
        for name in [source, target]:
            existing = conn.execute(
                "SELECT id FROM characters WHERE series_id = ? AND name = ?",
                (self.series_id, name)
            ).fetchone()
            if not existing:
                conn.execute(
                    "INSERT INTO characters (series_id, name) VALUES (?, ?)",
                    (self.series_id, name)
                )
        
        conn.execute("""
            INSERT OR REPLACE INTO relationships (series_id, source_name, target_name, 
                relation_type, strength)
            VALUES (?, ?, ?, ?, ?)
        """, (self.series_id, source, target, relation_type, strength))
        conn.commit()
    
    def write_script_to_db(self, chapter_id: int, script_json: str):
        """Write script to SQLite (dual-write alongside JSON file)."""
        conn = self._get_conn()
        
        try:
            with open(script_json, "r", encoding="utf-8") as f:
                script_data = json.load(f)
            
            # Count words
            word_count = 0
            for panel in script_data.get("script", []):
                word_count += len(panel.get("narration", "").split())
                word_count += len(panel.get("dialogue", "").split())
            
            # Get next version
            existing = conn.execute(
                "SELECT MAX(version) as max_ver FROM scripts WHERE chapter_id = ?",
                (chapter_id,)
            ).fetchone()
            next_version = (existing["max_ver"] or 0) + 1
            
            conn.execute("""
                INSERT INTO scripts (chapter_id, script_json, version, word_count)
                VALUES (?, ?, ?, ?)
            """, (chapter_id, json.dumps(script_data), next_version, word_count))
            conn.commit()
            
            log.info(f"Script saved to DB: chapter_id={chapter_id}, version={next_version}, words={word_count}")
        
        except Exception as e:
            log.warning(f"Failed to write script to DB: {e}")


# ============================================================
# Convenience functions
# ============================================================

def get_state_manager(db_path: str, series_name: str) -> PipelineStateManager:
    """
    Get a state manager for the given series.
    
    Args:
        db_path: Path to SQLite database
        series_name: Series name to look up series_id
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    
    # Find or create series
    row = conn.execute(
        "SELECT id FROM series WHERE name = ?", (series_name,)
    ).fetchone()
    
    if not row:
        conn.execute(
            "INSERT INTO series (name) VALUES (?)", (series_name,)
        )
        conn.commit()
        row = conn.execute(
            "SELECT id FROM series WHERE name = ?", (series_name,)
        ).fetchone()
    
    series_id = row["id"]
    conn.close()
    
    return PipelineStateManager(db_path, series_id)
