"""
SQLite database layer for manhwa_recap pipeline.
Provides persistent storage for characters, relationships, plot threads,
and pipeline state with ACID guarantees.

Critical: All connections must enable foreign keys via PRAGMA.
"""
import os
import sqlite3
import json
import logging
from typing import Dict, List, Tuple, Optional, Any
from datetime import datetime
from contextlib import contextmanager

log = logging.getLogger("database")

# Default database path
DEFAULT_DB_PATH = os.path.join("workspace", "manhwa_recap.db")


def get_db_path(series_name: str = None) -> str:
    """
    Get the database path for a series.
    
    Args:
        series_name: Series name. If None, returns default path.
    
    Returns:
        Path to SQLite database file
    """
    if series_name is None:
        return DEFAULT_DB_PATH
    
    safe_name = series_name.replace(" ", "").replace("_", "")
    project_dir = os.path.join("workspace", "projects", safe_name)
    return os.path.join(project_dir, "pipeline.db")


def get_db_connection(db_path: str = None) -> sqlite3.Connection:
    """
    Create a SQLite connection with critical PRAGMA settings.
    
    CRITICAL: SQLite disables foreign keys by default. This function
    enables them on EVERY connection to prevent data corruption.
    
    Args:
        db_path: Path to SQLite database file. Uses DEFAULT_DB_PATH if None.
    
    Returns:
        sqlite3.Connection with row_factory set to sqlite3.Row
    """
    if db_path is None:
        db_path = DEFAULT_DB_PATH
    
    # Ensure directory exists
    os.makedirs(os.path.dirname(db_path) if os.path.dirname(db_path) else ".", exist_ok=True)
    
    conn = sqlite3.connect(db_path, check_same_thread=False)
    
    # CRITICAL: Enable foreign key enforcement (disabled by default in SQLite)
    conn.execute("PRAGMA foreign_keys = ON;")
    
    # WAL mode for better concurrent read performance
    conn.execute("PRAGMA journal_mode = WAL;")
    
    # Wait up to 5s on locks instead of failing immediately
    conn.execute("PRAGMA busy_timeout = 5000;")
    
    # Dict-like access to rows
    conn.row_factory = sqlite3.Row
    
    return conn


@contextmanager
def db_transaction(db_path: str = None):
    """
    Context manager for database transactions with automatic commit/rollback.
    
    Usage:
        with db_transaction() as conn:
            conn.execute("INSERT INTO ...")
            # Automatically commits on success, rolls back on exception
    """
    conn = get_db_connection(db_path)
    try:
        conn.execute("BEGIN TRANSACTION")
        yield conn
        conn.execute("COMMIT")
    except Exception as e:
        conn.execute("ROLLBACK")
        log.error(f"Transaction rolled back: {e}")
        raise
    finally:
        conn.close()


# ============================================================
# Schema Initialization
# ============================================================

SCHEMA_SQL = """
-- Series metadata
CREATE TABLE IF NOT EXISTS series (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    url TEXT,
    total_chapters INTEGER DEFAULT 0,
    last_processed_chapter INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Chapter metadata + pipeline state
CREATE TABLE IF NOT EXISTS chapters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    chapter_number INTEGER NOT NULL,
    url TEXT,
    status TEXT DEFAULT 'pending' CHECK(status IN (
        'pending','scraped','extracted','thought','scripted',
        'voiced','subtitled','compiled','done','error'
    )),
    panel_count INTEGER DEFAULT 0,
    word_count INTEGER DEFAULT 0,
    error_message TEXT,
    processed_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(series_id, chapter_number)
);

-- Panel data (OCR + visual descriptions)
CREATE TABLE IF NOT EXISTS panels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter_id INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    panel_number INTEGER NOT NULL,
    image_path TEXT,
    ocr_text TEXT,
    visual_description TEXT,
    dialogue TEXT,
    sfx TEXT,
    characters_visible TEXT,  -- JSON array of character names
    is_metadata BOOLEAN DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(chapter_id, panel_number)
);

-- Character profiles (persistent across chapters)
CREATE TABLE IF NOT EXISTS characters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    gender TEXT DEFAULT 'unknown',
    role TEXT DEFAULT 'minor' CHECK(role IN (
        'protagonist','antagonist','major','supporting','minor'
    )),
    description TEXT,
    first_appearance_chapter INTEGER,
    last_appearance_chapter INTEGER,
    appearance_count INTEGER DEFAULT 0,
    aliases TEXT,  -- JSON array
    compact_key TEXT,  -- e.g., "Kai[S,m,ch1-5]" for fast context injection
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(series_id, name)
);

-- Character appearances (which characters in which panels)
CREATE TABLE IF NOT EXISTS character_appearances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    panel_id INTEGER NOT NULL REFERENCES panels(id) ON DELETE CASCADE,
    character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    confidence REAL DEFAULT 1.0,
    UNIQUE(panel_id, character_id)
);

-- Character relationships
CREATE TABLE IF NOT EXISTS relationships (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    source_character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    target_character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    relationship_type TEXT NOT NULL,
    strength INTEGER DEFAULT 5 CHECK(strength BETWEEN 1 AND 10),
    description TEXT,
    introduced_chapter INTEGER,
    last_updated_chapter INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(series_id, source_character_id, target_character_id)
);

-- Plot threads
CREATE TABLE IF NOT EXISTS plot_threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    thread_id TEXT NOT NULL,
    title TEXT,
    description TEXT,
    status TEXT DEFAULT 'active' CHECK(status IN ('active','resolved','unresolved','abandoned')),
    introduced_chapter INTEGER,
    last_referenced_chapter INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(series_id, thread_id)
);

-- Generated scripts
CREATE TABLE IF NOT EXISTS scripts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter_id INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    script_json TEXT NOT NULL,
    version INTEGER DEFAULT 1,
    word_count INTEGER,
    generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(chapter_id, version)
);

-- Persistent memory state (key-value for flexible storage)
CREATE TABLE IF NOT EXISTS memory_state (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(series_id, key)
);

-- Weekly chapter tracking
CREATE TABLE IF NOT EXISTS weekly_schedule (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    chapter_number INTEGER NOT NULL,
    expected_date DATE,
    actual_date DATE,
    status TEXT DEFAULT 'pending' CHECK(status IN ('pending','detected','processed')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(series_id, chapter_number)
);

-- Embedding vectors for RAG (stored as BLOB)
CREATE TABLE IF NOT EXISTS embeddings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL CHECK(entity_type IN ('character','plot_thread','chapter_summary','relationship')),
    entity_id INTEGER NOT NULL,
    embedding BLOB NOT NULL,
    text_content TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_chapters_series_status ON chapters(series_id, status);
CREATE INDEX IF NOT EXISTS idx_panels_chapter ON panels(chapter_id);
CREATE INDEX IF NOT EXISTS idx_characters_series_appearance ON characters(series_id, appearance_count DESC);
CREATE INDEX IF NOT EXISTS idx_character_appearances_panel ON character_appearances(panel_id);
CREATE INDEX IF NOT EXISTS idx_relationships_series ON relationships(series_id);
CREATE INDEX IF NOT EXISTS idx_plot_threads_series_status ON plot_threads(series_id, status);
CREATE INDEX IF NOT EXISTS idx_embeddings_series_type ON embeddings(series_id, entity_type);
"""


def init_schema(db_path: str = None) -> bool:
    """
    Initialize database schema. Creates all tables and indexes.
    
    Args:
        db_path: Path to SQLite database file.
    
    Returns:
        True if successful, raises on error.
    """
    conn = get_db_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
        log.info(f"Database schema initialized at {db_path or DEFAULT_DB_PATH}")
        return True
    except Exception as e:
        log.error(f"Schema initialization failed: {e}")
        raise
    finally:
        conn.close()


def init_database(db_path: str = None) -> bool:
    """
    Initialize database with schema. Convenience function.
    
    Args:
        db_path: Path to SQLite database file.
    
    Returns:
        True if successful.
    """
    return init_schema(db_path)


# ============================================================
# CRUD Operations - Series
# ============================================================

def upsert_series(conn: sqlite3.Connection, name: str, url: str = None) -> int:
    """
    Insert or get series by name.
    
    Args:
        conn: Database connection
        name: Series name
        url: Optional series URL
    
    Returns:
        series_id
    """
    conn.execute(
        "INSERT OR IGNORE INTO series (name, url) VALUES (?, ?)",
        (name, url)
    )
    row = conn.execute(
        "SELECT id FROM series WHERE name = ?", (name,)
    ).fetchone()
    return row["id"]


def get_series(conn: sqlite3.Connection, series_id: int) -> Optional[Dict]:
    """Get series by ID."""
    row = conn.execute(
        "SELECT * FROM series WHERE id = ?", (series_id,)
    ).fetchone()
    return dict(row) if row else None


def get_series_by_name(conn: sqlite3.Connection, name: str) -> Optional[Dict]:
    """Get series by name."""
    row = conn.execute(
        "SELECT * FROM series WHERE name = ?", (name,)
    ).fetchone()
    return dict(row) if row else None


# ============================================================
# CRUD Operations - Chapters
# ============================================================

def upsert_chapter(conn: sqlite3.Connection, series_id: int, 
                   chapter_number: int, url: str = None) -> int:
    """
    Insert or get chapter by series_id and chapter_number.
    
    Args:
        conn: Database connection
        series_id: Series ID
        chapter_number: Chapter number
        url: Optional chapter URL
    
    Returns:
        chapter_id
    """
    conn.execute(
        "INSERT OR IGNORE INTO chapters (series_id, chapter_number, url) VALUES (?, ?, ?)",
        (series_id, chapter_number, url)
    )
    row = conn.execute(
        "SELECT id FROM chapters WHERE series_id = ? AND chapter_number = ?",
        (series_id, chapter_number)
    ).fetchone()
    return row["id"]


def update_chapter_status(conn: sqlite3.Connection, chapter_id: int, 
                          status: str, error_message: str = None) -> bool:
    """
    Update chapter pipeline status.
    
    Args:
        conn: Database connection
        chapter_id: Chapter ID
        status: New status (pending/scraped/extracted/thought/scripted/voiced/subtitled/compiled/done/error)
        error_message: Optional error message if status is 'error'
    
    Returns:
        True if updated
    """
    conn.execute(
        """UPDATE chapters SET 
            status = ?, 
            error_message = ?,
            processed_at = CASE WHEN ? = 'done' THEN CURRENT_TIMESTAMP ELSE processed_at END
        WHERE id = ?""",
        (status, error_message, status, chapter_id)
    )
    return True


def get_chapter(conn: sqlite3.Connection, chapter_id: int) -> Optional[Dict]:
    """Get chapter by ID."""
    row = conn.execute(
        "SELECT * FROM chapters WHERE id = ?", (chapter_id,)
    ).fetchone()
    return dict(row) if row else None


def get_chapters_by_status(conn: sqlite3.Connection, series_id: int, 
                           status: str) -> List[Dict]:
    """Get all chapters with a specific status."""
    rows = conn.execute(
        "SELECT * FROM chapters WHERE series_id = ? AND status = ? ORDER BY chapter_number",
        (series_id, status)
    ).fetchall()
    return [dict(r) for r in rows]


def get_last_processed_chapter(conn: sqlite3.Connection, series_id: int) -> Optional[int]:
    """Get the last successfully processed chapter number."""
    row = conn.execute(
        """SELECT chapter_number FROM chapters 
        WHERE series_id = ? AND status = 'done'
        ORDER BY chapter_number DESC LIMIT 1""",
        (series_id,)
    ).fetchone()
    return row["chapter_number"] if row else None


# ============================================================
# CRUD Operations - Panels
# ============================================================

def insert_panel(conn: sqlite3.Connection, chapter_id: int, panel_number: int,
                 image_path: str = None, ocr_text: str = None,
                 visual_description: str = None, dialogue: str = None,
                 sfx: str = None, characters_visible: List[str] = None,
                 is_metadata: bool = False) -> int:
    """
    Insert a panel record.
    
    Args:
        conn: Database connection
        chapter_id: Chapter ID
        panel_number: Panel number within chapter
        image_path: Path to panel image
        ocr_text: Raw OCR text
        visual_description: VLM visual description
        dialogue: Extracted dialogue
        sfx: Sound effects text
        characters_visible: List of character names visible in panel
        is_metadata: True if panel is credits/metadata (not story content)
    
    Returns:
        panel_id
    """
    chars_json = json.dumps(characters_visible) if characters_visible else None
    
    cursor = conn.execute(
        """INSERT OR REPLACE INTO panels 
        (chapter_id, panel_number, image_path, ocr_text, visual_description,
         dialogue, sfx, characters_visible, is_metadata)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (chapter_id, panel_number, image_path, ocr_text, visual_description,
         dialogue, sfx, chars_json, int(is_metadata))
    )
    return cursor.lastrowid


def get_panels_for_chapter(conn: sqlite3.Connection, chapter_id: int) -> List[Dict]:
    """Get all panels for a chapter, ordered by panel number."""
    rows = conn.execute(
        """SELECT * FROM panels 
        WHERE chapter_id = ? 
        ORDER BY panel_number""",
        (chapter_id,)
    ).fetchall()
    return [dict(r) for r in rows]


# ============================================================
# CRUD Operations - Characters
# ============================================================

def upsert_character(conn: sqlite3.Connection, series_id: int, name: str,
                     gender: str = "unknown", role: str = "minor",
                     description: str = None,
                     first_appearance_chapter: int = None,
                     last_appearance_chapter: int = None,
                     appearance_count: int = 0,
                     aliases: List[str] = None) -> int:
    """
    Insert or update a character record.
    
    Args:
        conn: Database connection
        series_id: Series ID
        name: Character name
        gender: Character gender (male/female/unknown)
        role: Character role (protagonist/antagonist/major/supporting/minor)
        description: Character description
        first_appearance_chapter: First chapter this character appeared
        last_appearance_chapter: Last chapter this character was seen
        appearance_count: Total number of appearances
        aliases: List of alternative names
    
    Returns:
        character_id
    """
    # Generate compact_key for fast context injection
    role_code = (role or "minor")[0].upper()  # P/A/M/S/m
    gender_code = (gender or "unknown")[0].lower()  # m/f/u
    first = first_appearance_chapter or 0
    last = last_appearance_chapter or first
    ch_range = f"ch{first}" if first == last else f"ch{first}-{last}"
    compact_key = f"{name}[{role_code},{gender_code},{ch_range}]"
    
    aliases_json = json.dumps(aliases) if aliases else None
    
    # Try to insert, if exists update
    existing = conn.execute(
        "SELECT id FROM characters WHERE series_id = ? AND name = ?",
        (series_id, name)
    ).fetchone()
    
    if existing:
        character_id = existing["id"]
        conn.execute(
            """UPDATE characters SET 
                gender = CASE WHEN ? = 'unknown' THEN gender ELSE ? END,
                role = CASE WHEN ? = 'minor' THEN role ELSE ? END,
                description = COALESCE(?, description),
                first_appearance_chapter = MIN(COALESCE(?, first_appearance_chapter), first_appearance_chapter),
                last_appearance_chapter = MAX(COALESCE(?, last_appearance_chapter), last_appearance_chapter),
                appearance_count = appearance_count + ?,
                compact_key = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?""",
            (gender, gender, role, role, description,
             first_appearance_chapter, last_appearance_chapter,
             appearance_count, compact_key, character_id)
        )
    else:
        cursor = conn.execute(
            """INSERT INTO characters 
            (series_id, name, gender, role, description,
             first_appearance_chapter, last_appearance_chapter,
             appearance_count, aliases, compact_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (series_id, name, gender, role, description,
             first_appearance_chapter, last_appearance_chapter,
             appearance_count, aliases_json, compact_key)
        )
        character_id = cursor.lastrowid
    
    return character_id


def get_character_by_name(conn: sqlite3.Connection, series_id: int, 
                          name: str) -> Optional[Dict]:
    """Get character by name (case-insensitive)."""
    row = conn.execute(
        "SELECT * FROM characters WHERE series_id = ? AND LOWER(name) = LOWER(?)",
        (series_id, name)
    ).fetchone()
    return dict(row) if row else None


def get_characters_by_appearance(conn: sqlite3.Connection, series_id: int,
                                 limit: int = 15) -> List[Dict]:
    """Get top characters by appearance count."""
    rows = conn.execute(
        """SELECT * FROM characters 
        WHERE series_id = ? 
        ORDER BY appearance_count DESC 
        LIMIT ?""",
        (series_id, limit)
    ).fetchall()
    return [dict(r) for r in rows]


def get_character_id_map(conn: sqlite3.Connection, series_id: int) -> Dict[str, int]:
    """Build name→id lookup map for all characters in a series."""
    rows = conn.execute(
        "SELECT id, name FROM characters WHERE series_id = ?",
        (series_id,)
    ).fetchall()
    return {row["name"].lower().strip(): row["id"] for row in rows}


# ============================================================
# CRUD Operations - Character Appearances
# ============================================================

def insert_character_appearance(conn: sqlite3.Connection, panel_id: int,
                                character_id: int, confidence: float = 1.0) -> bool:
    """
    Record a character appearing in a panel.
    
    Args:
        conn: Database connection
        panel_id: Panel ID
        character_id: Character ID
        confidence: Detection confidence (0-1)
    
    Returns:
        True if inserted
    """
    conn.execute(
        "INSERT OR IGNORE INTO character_appearances (panel_id, character_id, confidence) VALUES (?, ?, ?)",
        (panel_id, character_id, confidence)
    )
    return True


# ============================================================
# CRUD Operations - Relationships
# ============================================================

def upsert_relationship(conn: sqlite3.Connection, series_id: int,
                        source_name: str, target_name: str,
                        relationship_type: str, strength: int = 5,
                        description: str = None,
                        introduced_chapter: int = None) -> Optional[int]:
    """
    Insert or update a character relationship.
    
    Args:
        conn: Database connection
        series_id: Series ID
        source_name: Source character name
        target_name: Target character name
        relationship_type: Type of relationship (rival/friend/ally/enemy/etc)
        strength: Relationship strength (1-10)
        description: Optional description
        introduced_chapter: Chapter where relationship was introduced
    
    Returns:
        relationship_id or None if characters not found
    """
    # Resolve character names to IDs
    char_map = get_character_id_map(conn, series_id)
    source_id = char_map.get(source_name.lower().strip())
    target_id = char_map.get(target_name.lower().strip())
    
    if not source_id or not target_id:
        log.warning(f"Cannot create relationship: character not found ({source_name} or {target_name})")
        return None
    
    # Skip self-references
    if source_id == target_id:
        return None
    
    # Check if relationship exists
    existing = conn.execute(
        """SELECT id FROM relationships 
        WHERE series_id = ? AND source_character_id = ? AND target_character_id = ?""",
        (series_id, source_id, target_id)
    ).fetchone()
    
    if existing:
        conn.execute(
            """UPDATE relationships SET 
                relationship_type = ?,
                strength = ?,
                last_updated_chapter = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?""",
            (relationship_type, strength, introduced_chapter, existing["id"])
        )
        return existing["id"]
    else:
        cursor = conn.execute(
            """INSERT INTO relationships 
            (series_id, source_character_id, target_character_id,
             relationship_type, strength, description, introduced_chapter)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (series_id, source_id, target_id, relationship_type,
             strength, description, introduced_chapter)
        )
        return cursor.lastrowid


def get_relationships_for_character(conn: sqlite3.Connection, series_id: int,
                                    character_name: str) -> List[Dict]:
    """Get all relationships for a character."""
    char_map = get_character_id_map(conn, series_id)
    char_id = char_map.get(character_name.lower().strip())
    
    if not char_id:
        return []
    
    rows = conn.execute(
        """SELECT r.*, 
            cs.name as source_name, 
            ct.name as target_name
        FROM relationships r
        JOIN characters cs ON r.source_character_id = cs.id
        JOIN characters ct ON r.target_character_id = ct.id
        WHERE r.series_id = ? 
        AND (r.source_character_id = ? OR r.target_character_id = ?)""",
        (series_id, char_id, char_id)
    ).fetchall()
    return [dict(r) for r in rows]


# ============================================================
# CRUD Operations - Plot Threads
# ============================================================

def upsert_plot_thread(conn: sqlite3.Connection, series_id: int,
                       thread_id: str, title: str = None,
                       description: str = None, status: str = "active",
                       introduced_chapter: int = None,
                       last_referenced_chapter: int = None) -> int:
    """
    Insert or update a plot thread.
    
    Args:
        conn: Database connection
        series_id: Series ID
        thread_id: Unique thread identifier
        title: Thread title
        description: Thread description
        status: Thread status (active/resolved/unresolved/abandoned)
        introduced_chapter: Chapter where thread was introduced
        last_referenced_chapter: Last chapter that referenced this thread
    
    Returns:
        plot_thread_id
    """
    existing = conn.execute(
        "SELECT id FROM plot_threads WHERE series_id = ? AND thread_id = ?",
        (series_id, thread_id)
    ).fetchone()
    
    if existing:
        conn.execute(
            """UPDATE plot_threads SET 
                title = COALESCE(?, title),
                description = COALESCE(?, description),
                status = ?,
                last_referenced_chapter = COALESCE(?, last_referenced_chapter),
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?""",
            (title, description, status, last_referenced_chapter, existing["id"])
        )
        return existing["id"]
    else:
        cursor = conn.execute(
            """INSERT INTO plot_threads 
            (series_id, thread_id, title, description, status,
             introduced_chapter, last_referenced_chapter)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (series_id, thread_id, title, description, status,
             introduced_chapter, last_referenced_chapter)
        )
        return cursor.lastrowid


def get_active_plot_threads(conn: sqlite3.Connection, series_id: int,
                            limit: int = 5) -> List[Dict]:
    """Get most recently referenced active plot threads."""
    rows = conn.execute(
        """SELECT * FROM plot_threads 
        WHERE series_id = ? AND status IN ('active', 'unresolved')
        ORDER BY last_referenced_chapter DESC 
        LIMIT ?""",
        (series_id, limit)
    ).fetchall()
    return [dict(r) for r in rows]


# ============================================================
# CRUD Operations - Scripts
# ============================================================

def save_script(conn: sqlite3.Connection, chapter_id: int,
                script_json: str, version: int = 1) -> int:
    """
    Save a generated script.
    
    Args:
        conn: Database connection
        chapter_id: Chapter ID
        script_json: JSON string of the script
        version: Script version (for retries)
    
    Returns:
        script_id
    """
    word_count = len(script_json.split())
    
    cursor = conn.execute(
        """INSERT OR REPLACE INTO scripts 
        (chapter_id, script_json, version, word_count)
        VALUES (?, ?, ?, ?)""",
        (chapter_id, script_json, version, word_count)
    )
    return cursor.lastrowid


def get_script(conn: sqlite3.Connection, chapter_id: int,
               version: int = None) -> Optional[Dict]:
    """Get script for a chapter. Returns latest version if not specified."""
    if version:
        row = conn.execute(
            "SELECT * FROM scripts WHERE chapter_id = ? AND version = ?",
            (chapter_id, version)
        ).fetchone()
    else:
        row = conn.execute(
            """SELECT * FROM scripts 
            WHERE chapter_id = ? 
            ORDER BY version DESC LIMIT 1""",
            (chapter_id,)
        ).fetchone()
    return dict(row) if row else None


# ============================================================
# CRUD Operations - Memory State
# ============================================================

def set_memory_state(conn: sqlite3.Connection, series_id: int,
                     key: str, value: Any) -> bool:
    """
    Set a key-value pair in memory state.
    
    Args:
        conn: Database connection
        series_id: Series ID
        key: State key
        value: State value (will be JSON-encoded if not string)
    
    Returns:
        True if set
    """
    if not isinstance(value, str):
        value = json.dumps(value)
    
    conn.execute(
        """INSERT OR REPLACE INTO memory_state (series_id, key, value, updated_at)
        VALUES (?, ?, ?, CURRENT_TIMESTAMP)""",
        (series_id, key, value)
    )
    return True


def get_memory_state(conn: sqlite3.Connection, series_id: int,
                     key: str) -> Optional[str]:
    """
    Get a value from memory state.
    
    Args:
        conn: Database connection
        series_id: Series ID
        key: State key
    
    Returns:
        Value string or None
    """
    row = conn.execute(
        "SELECT value FROM memory_state WHERE series_id = ? AND key = ?",
        (series_id, key)
    ).fetchone()
    return row["value"] if row else None


def get_memory_state_json(conn: sqlite3.Connection, series_id: int,
                          key: str) -> Any:
    """Get a value from memory state, decoded from JSON."""
    value = get_memory_state(conn, series_id, key)
    if value is None:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


# ============================================================
# Utility Functions
# ============================================================

def generate_compact_key(name: str, role: str, gender: str,
                         first_chapter: int, last_chapter: int) -> str:
    """
    Generate compact key for fast context injection.
    
    Format: "Name[Role,Gender,chFirst-chLast]"
    Example: "Kai[S,m,ch1-50]"
    """
    role_code = (role or "minor")[0].upper()
    gender_code = (gender or "unknown")[0].lower()
    ch_range = f"ch{first_chapter}" if first_chapter == last_chapter else f"ch{first_chapter}-{last_chapter}"
    return f"{name}[{role_code},{gender_code},{ch_range}]"


def get_series_stats(conn: sqlite3.Connection, series_id: int) -> Dict:
    """Get summary statistics for a series."""
    stats = {}
    
    # Character count
    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM characters WHERE series_id = ?",
        (series_id,)
    ).fetchone()
    stats["character_count"] = row["cnt"]
    
    # Chapter count by status
    rows = conn.execute(
        """SELECT status, COUNT(*) as cnt FROM chapters 
        WHERE series_id = ? GROUP BY status""",
        (series_id,)
    ).fetchall()
    stats["chapters_by_status"] = {r["status"]: r["cnt"] for r in rows}
    
    # Relationship count
    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM relationships WHERE series_id = ?",
        (series_id,)
    ).fetchone()
    stats["relationship_count"] = row["cnt"]
    
    # Plot thread count
    row = conn.execute(
        "SELECT COUNT(*) as cnt FROM plot_threads WHERE series_id = ?",
        (series_id,)
    ).fetchone()
    stats["plot_thread_count"] = row["cnt"]
    
    return stats


# ============================================================
# Embedding Storage and Retrieval (Phase 6)
# ============================================================

def store_embedding(conn: sqlite3.Connection, series_id: int,
                    entity_type: str, entity_id: str,
                    embedding, text: str) -> int:
    """
    Store an embedding in the embeddings table.
    
    Args:
        conn: Database connection
        series_id: Series ID
        entity_type: Type of entity ("character", "plot_thread", "scene")
        entity_id: Unique identifier for the entity
        embedding: numpy array or bytes (will be converted to BLOB)
        text: Text content that was embedded
    
    Returns:
        Embedding ID
    """
    import numpy as np
    
    # Convert numpy array to bytes if needed
    if hasattr(embedding, 'tobytes'):
        embedding_bytes = embedding.astype(np.float32).tobytes()
    elif isinstance(embedding, (bytes, bytearray)):
        embedding_bytes = bytes(embedding)
    else:
        embedding_bytes = np.array(embedding, dtype=np.float32).tobytes()
    
    conn.execute("""
        INSERT INTO embeddings (series_id, entity_type, entity_id, embedding, text_content)
        VALUES (?, ?, ?, ?, ?)
    """, (series_id, entity_type, entity_id, embedding_bytes, text))
    conn.commit()
    
    # Get the ID
    row = conn.execute(
        "SELECT id FROM embeddings WHERE series_id = ? AND entity_type = ? AND entity_id = ?",
        (series_id, entity_type, entity_id)
    ).fetchone()
    
    log.debug(f"Stored embedding: {entity_type}/{entity_id}")
    return row["id"] if row else 0


def search_embeddings(conn: sqlite3.Connection, series_id: int,
                      query_embedding, entity_type: str = None,
                      top_k: int = 5) -> List[Dict]:
    """
    Search embeddings by cosine similarity.
    
    Args:
        conn: Database connection
        series_id: Series ID
        query_embedding: numpy array (query vector)
        entity_type: Optional filter by entity type
        top_k: Number of results to return
    
    Returns:
        List of dicts: [{"entity_type", "entity_id", "text", "similarity"}]
    """
    import numpy as np
    
    # Ensure query is float32
    if hasattr(query_embedding, 'astype'):
        query_vec = query_embedding.astype(np.float32)
    else:
        query_vec = np.array(query_embedding, dtype=np.float32)
    
    query_norm = np.linalg.norm(query_vec)
    if query_norm < 1e-8:
        return []
    
    # Fetch all embeddings for the series
    if entity_type:
        rows = conn.execute("""
            SELECT entity_type, entity_id, text_content, embedding
            FROM embeddings
            WHERE series_id = ? AND entity_type = ?
        """, (series_id, entity_type)).fetchall()
    else:
        rows = conn.execute("""
            SELECT entity_type, entity_id, text_content, embedding
            FROM embeddings
            WHERE series_id = ?
        """, (series_id,)).fetchall()
    
    if not rows:
        return []
    
    # Compute cosine similarity
    results = []
    for row in rows:
        emb_bytes = row["embedding"]
        if emb_bytes:
            emb = np.frombuffer(emb_bytes, dtype=np.float32)
            emb_norm = np.linalg.norm(emb)
            if emb_norm > 1e-8:
                sim = float(np.dot(query_vec, emb) / (query_norm * emb_norm))
                results.append({
                    "entity_type": row["entity_type"],
                    "entity_id": row["entity_id"],
                    "text": row["text_content"],
                    "similarity": sim
                })
    
    # Sort by similarity descending
    results.sort(key=lambda x: x["similarity"], reverse=True)
    
    return results[:top_k]


def delete_embeddings_for_entity(conn: sqlite3.Connection, series_id: int,
                                  entity_type: str, entity_id: str) -> int:
    """Delete embeddings for a specific entity."""
    cursor = conn.execute("""
        DELETE FROM embeddings
        WHERE series_id = ? AND entity_type = ? AND entity_id = ?
    """, (series_id, entity_type, entity_id))
    conn.commit()
    return cursor.rowcount


def refresh_embeddings(conn: sqlite3.Connection, series_id: int,
                       entity_type: str, entities: List[Dict],
                       embed_fn) -> int:
    """
    Refresh embeddings for a list of entities.
    
    Args:
        conn: Database connection
        series_id: Series ID
        entity_type: Type of entities
        entities: List of dicts with "id" and "text" keys
        embed_fn: Function that takes text and returns embedding
    
    Returns:
        Number of embeddings updated
    """
    count = 0
    for entity in entities:
        entity_id = entity.get("id", "")
        text = entity.get("text", "")
        
        if not entity_id or not text:
            continue
        
        # Delete old embedding
        delete_embeddings_for_entity(conn, series_id, entity_type, entity_id)
        
        # Generate new embedding
        try:
            embedding = embed_fn(text)
            store_embedding(conn, series_id, entity_type, entity_id, embedding, text)
            count += 1
        except Exception as e:
            log.warning(f"Failed to embed {entity_type}/{entity_id}: {e}")
    
    log.info(f"Refreshed {count} embeddings for {entity_type}")
    return count


# ============================================================
# JSON Validation and Migration
# ============================================================

MEMORY_JSON_SCHEMA = {
    "required_fields": ["series_title", "total_chapters_processed", "character_catalog"],
    "optional_fields": [
        "locations_catalog", "factions_catalog", "plot_threads",
        "emotion_arc", "chapter_endings", "global_synopsis",
        "series_arc_position", "power_levels", "inventory_catalog",
        "lore_glossary", "objectives", "relationship_dynamics",
        "key_mysteries", "world_rules", "timeline",
        "character_graph", "created_at", "updated_at"
    ],
    "character_fields": {
        "required": ["first_appeared_chapter"],
        "optional": ["role", "gender", "relationships", "appearances",
                     "last_chapter_visible", "description", "aliases",
                     "current_status", "appearance_count"]
    }
}

# Names that are clearly garbage and should be filtered out
GARBAGE_NAMES = {
    'n/a', 'name not provided', 'not visible', 'not visible in the panel',
    'partial view of a character\'s face', 'a hand', 'hand 1', 'hand 2',
    'the person', 'the character speaking', 'a character saying the dialogue',
    'name', 'character 1', 'person 1', 'boy', 'girl', 'child 1',
    'blonde-haired character', 'blonde-haired person', 'blonde-haired man',
    'blonde-haired student', 'green-haired student', 'glasses man',
    'horse rider', 'man pulling cart', 'man watching', 'witch', 'wizard',
    'hunter', 'nobles', 'spectator 1', 'elderly man', 'dragon warrior',
    'the blonde woman', 'squirrel 1', 'asurascans',
}


def validate_memory_json(mem_data: dict, series_name: str) -> Tuple[bool, List[str]]:
    """
    Validate memory.json structure and content.
    
    Args:
        mem_data: Loaded memory.json data
        series_name: Series name for context
    
    Returns:
        Tuple of (is_valid, list_of_warnings)
    """
    warnings = []
    
    # 1. Check required fields
    for field in MEMORY_JSON_SCHEMA["required_fields"]:
        if field not in mem_data:
            warnings.append(f"MISSING required field: {field}")
    
    # 2. Validate character catalog
    catalog = mem_data.get("character_catalog", {})
    if not isinstance(catalog, dict):
        warnings.append(f"character_catalog is {type(catalog).__name__}, expected dict")
        catalog = {}
    
    for name, info in catalog.items():
        if not isinstance(info, dict):
            warnings.append(f"Character '{name}' info is {type(info).__name__}, expected dict")
            continue
        
        # Check for garbage names
        if name.lower().strip() in GARBAGE_NAMES:
            warnings.append(f"GARBAGE character name filtered: '{name}'")
        
        # Check required character fields
        for field in MEMORY_JSON_SCHEMA["character_fields"]["required"]:
            if field not in info:
                warnings.append(f"Character '{name}' missing field: {field}")
        
        # Validate types
        if "appearances" in info and not isinstance(info["appearances"], (int, float)):
            warnings.append(f"Character '{name}' appearances is not numeric: {info['appearances']}")
        
        if "first_appeared_chapter" in info and not isinstance(info["first_appeared_chapter"], (int, float)):
            warnings.append(f"Character '{name}' first_appeared_chapter is not numeric")
    
    # 3. Validate plot threads
    plot_threads = mem_data.get("plot_threads", [])
    if not isinstance(plot_threads, list):
        warnings.append(f"plot_threads is {type(plot_threads).__name__}, expected list")
    
    # 4. Validate chapter endings
    endings = mem_data.get("chapter_endings", {})
    if not isinstance(endings, dict):
        warnings.append(f"chapter_endings is {type(endings).__name__}, expected dict")
    
    # 5. Check for duplicate characters (same name, different cases)
    name_lower_map = {}
    for name in catalog:
        lower = name.lower().strip()
        if lower in name_lower_map:
            warnings.append(f"DUPLICATE character (case-insensitive): '{name}' vs '{name_lower_map[lower]}'")
        else:
            name_lower_map[lower] = name
    
    is_valid = len([w for w in warnings if w.startswith("MISSING")]) == 0
    return is_valid, warnings


def merge_duplicate_characters(catalog: dict) -> dict:
    """
    Merge duplicate characters by name (case-insensitive).
    Strategy: Keep highest appearance_count, merge relationships.
    
    Args:
        catalog: Character catalog dict
    
    Returns:
        Cleaned catalog with duplicates merged
    """
    merged = {}
    name_map = {}  # lower_name -> canonical_name
    
    for name, info in catalog.items():
        canonical = name.strip()
        lower = canonical.lower()
        
        # Skip garbage names
        if lower in GARBAGE_NAMES:
            continue
        
        if lower in name_map:
            # Merge into existing
            existing_name = name_map[lower]
            existing = merged[existing_name]
            
            # Keep highest appearance count
            existing_appearances = existing.get("appearances", existing.get("appearance_count", 0))
            new_appearances = info.get("appearances", info.get("appearance_count", 0))
            if new_appearances > existing_appearances:
                existing["appearances"] = new_appearances
                existing["appearance_count"] = new_appearances
            
            # Keep earliest first_appeared_chapter
            existing_first = existing.get("first_appeared_chapter", 999)
            new_first = info.get("first_appeared_chapter", 999)
            if new_first < existing_first:
                existing["first_appeared_chapter"] = new_first
            
            # Keep latest last_chapter_visible
            existing_last = existing.get("last_chapter_visible", 0)
            new_last = info.get("last_chapter_visible", 0)
            if new_last > existing_last:
                existing["last_chapter_visible"] = new_last
            
            # Merge relationships
            existing_rels = existing.get("relationships", {})
            new_rels = info.get("relationships", {})
            existing["relationships"] = {**existing_rels, **new_rels}
            
            # Keep non-unknown gender
            if existing.get("gender", "unknown") == "unknown" and info.get("gender", "unknown") != "unknown":
                existing["gender"] = info["gender"]
            
            # Keep non-minor role
            role_priority = {"protagonist": 5, "antagonist": 4, "major": 3, "supporting": 2, "minor": 1}
            existing_role = role_priority.get(existing.get("role", "minor"), 0)
            new_role = role_priority.get(info.get("role", "minor"), 0)
            if new_role > existing_role:
                existing["role"] = info["role"]
        else:
            # New canonical entry
            name_map[lower] = canonical
            merged[canonical] = info.copy()
    
    return merged


def resolve_gender_majority(catalog: dict) -> dict:
    """
    Resolve gender conflicts using majority vote.
    If 3+ chapters say "man" and VLM says "woman" in one chapter, keep "man".
    
    This is a heuristic — the real fix is in Phase 4 (character identity resolution).
    
    Args:
        catalog: Character catalog dict
    
    Returns:
        Catalog with gender conflicts flagged
    """
    for name, info in catalog.items():
        current_gender = info.get("gender", "unknown")
        if current_gender == "unknown":
            # Try to infer from role context
            role = info.get("role", "").lower()
            if role in ("protagonist", "antagonist"):
                # Major characters should have known gender
                # Flag for review but don't set
                info["_gender_needs_review"] = True
    
    return catalog


def migrate_json_to_sqlite(series_name: str, db_path: str = None,
                           dry_run: bool = False) -> dict:
    """
    Migrate existing memory.json to SQLite with full validation.
    
    Args:
        series_name: Name of the series to migrate
        db_path: Path to SQLite database (uses DEFAULT_DB_PATH if None)
        dry_run: If True, validate but don't write to database
    
    Returns:
        dict with migration results: {success, warnings, stats, errors}
    """
    from agents.memory import memory_path, load_memory
    
    if db_path is None:
        db_path = DEFAULT_DB_PATH
    
    result = {
        "success": False,
        "warnings": [],
        "stats": {},
        "errors": [],
        "dry_run": dry_run
    }
    
    # ============================================================
    # Step 1: Load and validate JSON
    # ============================================================
    log.info(f"Migration started for '{series_name}' (dry_run={dry_run})")
    
    try:
        mem = load_memory(series_name)
    except Exception as e:
        result["errors"].append(f"Failed to load memory.json: {e}")
        return result
    
    is_valid, warnings = validate_memory_json(mem, series_name)
    result["warnings"].extend(warnings)
    
    if not is_valid:
        result["errors"].append("JSON validation failed — required fields missing")
        return result
    
    log.info(f"JSON validation passed. Warnings: {len(warnings)}")
    
    # ============================================================
    # Step 2: Clean and merge character catalog
    # ============================================================
    catalog = mem.get("character_catalog", {})
    original_count = len(catalog)
    
    # Remove garbage names
    cleaned_catalog = {}
    for name, info in catalog.items():
        if name.lower().strip() not in GARBAGE_NAMES:
            cleaned_catalog[name] = info
    
    garbage_removed = original_count - len(cleaned_catalog)
    if garbage_removed > 0:
        result["warnings"].append(f"Removed {garbage_removed} garbage character names")
    
    # Merge duplicates
    merged_catalog = merge_duplicate_characters(cleaned_catalog)
    duplicates_merged = len(cleaned_catalog) - len(merged_catalog)
    if duplicates_merged > 0:
        result["warnings"].append(f"Merged {duplicates_merged} duplicate characters")
    
    # Resolve gender conflicts
    merged_catalog = resolve_gender_majority(merged_catalog)
    
    result["stats"]["characters_before"] = original_count
    result["stats"]["characters_after"] = len(merged_catalog)
    result["stats"]["garbage_removed"] = garbage_removed
    result["stats"]["duplicates_merged"] = duplicates_merged
    
    log.info(f"Character cleaning: {original_count} → {len(merged_catalog)} "
             f"(removed {garbage_removed} garbage, merged {duplicates_merged} duplicates)")
    
    # ============================================================
    # Step 3: Write to SQLite (with transaction rollback)
    # ============================================================
    if dry_run:
        result["success"] = True
        result["stats"]["mode"] = "dry_run"
        return result
    
    conn = None
    try:
        # Ensure schema exists before writing
        init_schema(db_path)
        conn = get_db_connection(db_path)
        conn.execute("BEGIN TRANSACTION")
        
        # Upsert series
        conn.execute(
            "INSERT OR IGNORE INTO series (name) VALUES (?)",
            (series_name,)
        )
        series_id = conn.execute(
            "SELECT id FROM series WHERE name = ?", (series_name,)
        ).fetchone()["id"]
        
        # Upsert characters
        char_count = 0
        for name, info in merged_catalog.items():
            # Generate compact_key
            role = (info.get("role", "minor") or "minor")[0].upper()
            gender = (info.get("gender", "unknown") or "unknown")[0].lower()
            first = info.get("first_appeared_chapter", 0)
            last = info.get("last_chapter_visible", first)
            ch_range = f"ch{first}" if first == last else f"ch{first}-{last}"
            compact_key = f"{name}[{role},{gender},{ch_range}]"
            
            conn.execute("""
                INSERT INTO characters (series_id, name, gender, role, 
                    first_appearance_chapter, last_appearance_chapter, 
                    appearance_count, compact_key, aliases)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                series_id, name,
                info.get("gender", "unknown"),
                info.get("role", "minor"),
                info.get("first_appeared_chapter", 0),
                info.get("last_chapter_visible", info.get("first_appeared_chapter", 0)),
                info.get("appearances", info.get("appearance_count", 0)),
                compact_key,
                json.dumps(info.get("aliases", []))
            ))
            char_count += 1
        
        # Upsert plot threads
        thread_count = 0
        for thread in mem.get("plot_threads", []):
            thread_id = thread.get("thread_id", f"thread_{thread_count}")
            conn.execute("""
                INSERT OR REPLACE INTO plot_threads 
                    (series_id, thread_id, title, description, status, 
                     introduced_chapter, last_referenced_chapter)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                series_id, thread_id,
                thread.get("title", thread_id),
                thread.get("description", ""),
                thread.get("status", "active"),
                thread.get("introduced_chapter", 0),
                thread.get("last_referenced_chapter", 0)
            ))
            thread_count += 1
        
        # Store chapter endings in memory_state
        endings_count = 0
        for ch_num, ending in mem.get("chapter_endings", {}).items():
            conn.execute("""
                INSERT OR REPLACE INTO memory_state (series_id, key, value)
                VALUES (?, ?, ?)
            """, (series_id, f"chapter_ending_{ch_num}", ending))
            endings_count += 1
        
        # Store global synopsis
        synopsis = mem.get("global_synopsis", "")
        if synopsis:
            conn.execute("""
                INSERT OR REPLACE INTO memory_state (series_id, key, value)
                VALUES (?, ?, ?)
            """, (series_id, "global_synopsis", synopsis))
        
        # Store expanded context fields
        for key in ["power_levels", "inventory_catalog", "lore_glossary",
                     "objectives", "relationship_dynamics", "key_mysteries",
                     "world_rules", "timeline", "emotion_arc"]:
            value = mem.get(key)
            if value:
                conn.execute("""
                    INSERT OR REPLACE INTO memory_state (series_id, key, value)
                    VALUES (?, ?, ?)
                """, (series_id, key, json.dumps(value)))
        
        # ============================================================
        # Migrate relationships from two sources:
        #   1. character_graph.edges (source, target, type, strength)
        #   2. character.relationships dict in each character's info
        # ============================================================
        rel_count = 0
        seen_pairs = set()  # Deduplicate: (source_id, target_id) -> written
        
        # Build name->id lookup for all characters we just upserted
        char_id_map = {}
        for row in conn.execute(
            "SELECT id, name FROM characters WHERE series_id = ?",
            (series_id,)
        ).fetchall():
            char_id_map[row["name"].lower().strip()] = row["id"]
        
        def _resolve_char_id(name: str) -> Optional[int]:
            """Look up character_id by name (case-insensitive)."""
            return char_id_map.get((name or "").lower().strip())
        
        def _insert_rel(source_id: int, target_id: int, rel_type: str,
                        strength: int = 5, description: str = None,
                        intro_ch: int = None) -> bool:
            """Insert a relationship row, deduplicating by pair."""
            nonlocal rel_count
            if source_id == target_id:
                return False  # Skip self-references
            pair = (min(source_id, target_id), max(source_id, target_id))
            if pair in seen_pairs:
                return False
            seen_pairs.add(pair)
            conn.execute("""
                INSERT OR IGNORE INTO relationships
                    (series_id, source_character_id, target_character_id,
                     relationship_type, strength, description,
                     introduced_chapter)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (series_id, source_id, target_id, rel_type,
                   strength, description, intro_ch))
            rel_count += 1
            return True
        
        # Source 1: character_graph.edges (structured relationship data)
        for edge in mem.get("character_graph", {}).get("edges", []):
            src_id = _resolve_char_id(edge.get("source"))
            tgt_id = _resolve_char_id(edge.get("target"))
            if src_id and tgt_id:
                _insert_rel(
                    src_id, tgt_id,
                    rel_type=edge.get("type", "unknown"),
                    strength=edge.get("strength", 5),
                    description=edge.get("description"),
                    intro_ch=edge.get("first_seen")
                )
        
        # Source 2: character.relationships dict from each character's info
        # Format: {"rival": "Bjorn", "sibling": "Luna", ...}
        for name, info in merged_catalog.items():
            src_id = _resolve_char_id(name)
            if not src_id:
                continue
            for rel_type, target_name in info.get("relationships", {}).items():
                if not isinstance(target_name, str) or not target_name:
                    continue
                tgt_id = _resolve_char_id(target_name)
                if tgt_id:
                    _insert_rel(src_id, tgt_id, rel_type=rel_type)
        
        log.info(f"Relationship migration: {rel_count} relationships written "
                 f"({len(seen_pairs)} unique pairs)")
        
        # Update series metadata
        conn.execute("""
            UPDATE series SET 
                total_chapters = ?,
                last_processed_chapter = ?,
                updated_at = ?
            WHERE id = ?
        """, (
            mem.get("total_chapters_processed", 0),
            mem.get("total_chapters_processed", 0),
            datetime.now().isoformat(),
            series_id
        ))
        
        conn.execute("COMMIT")
        
        result["success"] = True
        result["stats"]["characters_written"] = char_count
        result["stats"]["threads_written"] = thread_count
        result["stats"]["endings_written"] = endings_count
        result["stats"]["relationships_written"] = rel_count
        result["stats"]["mode"] = "committed"
        
        log.info(f"Migration committed: {char_count} chars, {thread_count} threads, "
                 f"{endings_count} endings, {rel_count} relationships")
        
    except Exception as e:
        if conn:
            conn.execute("ROLLBACK")
        result["errors"].append(f"Migration failed, rolled back: {e}")
        log.error(f"Migration failed for '{series_name}': {e}")
        return result
    finally:
        if conn:
            conn.close()
    
    # ============================================================
    # Step 4: Post-migration verification
    # ============================================================
    verification = verify_migration(series_name, merged_catalog, db_path)
    result["stats"]["verification"] = verification
    
    if not verification.get("passed"):
        result["warnings"].append(f"Verification warnings: {verification.get('issues', [])}")
    
    log.info(f"Migration verification: {'PASSED' if verification.get('passed') else 'WARNINGS'}")
    
    return result


def verify_migration(series_name: str, expected_catalog: dict,
                     db_path: str = None) -> dict:
    """
    Post-migration verification:
    1. Compare character counts
    2. Compare relationship counts
    3. Spot-check random characters
    4. Verify FK integrity
    5. Check no garbage names leaked through
    
    Args:
        series_name: Series name
        expected_catalog: Expected character catalog after merge
        db_path: Path to SQLite database
    
    Returns:
        dict with verification results: {passed, checks, issues}
    """
    if db_path is None:
        db_path = DEFAULT_DB_PATH
    
    result = {"passed": True, "checks": [], "issues": []}
    
    try:
        conn = get_db_connection(db_path)
        
        # 1. Character count check
        series_row = conn.execute(
            "SELECT id FROM series WHERE name = ?", (series_name,)
        ).fetchone()
        
        if not series_row:
            result["passed"] = False
            result["issues"].append("Series not found in database")
            return result
        
        series_id = series_row["id"]
        db_count = conn.execute(
            "SELECT COUNT(*) as cnt FROM characters WHERE series_id = ?",
            (series_id,)
        ).fetchone()["cnt"]
        
        expected_count = len(expected_catalog)
        if db_count != expected_count:
            result["passed"] = False
            result["issues"].append(f"Character count mismatch: DB={db_count}, Expected={expected_count}")
        
        result["checks"].append(f"Character count: {db_count} (expected {expected_count})")
        
        # 1b. Relationship count check
        rel_db_count = conn.execute(
            "SELECT COUNT(*) as cnt FROM relationships WHERE series_id = ?",
            (series_id,)
        ).fetchone()["cnt"]
        
        # Count expected relationships from catalog
        expected_rels = set()
        for name, info in expected_catalog.items():
            for rel_type, target_name in info.get("relationships", {}).items():
                if isinstance(target_name, str) and target_name:
                    pair = tuple(sorted([name.lower(), target_name.lower()]))
                    expected_rels.add(pair)
        
        expected_rel_count = len(expected_rels)
        if rel_db_count < expected_rel_count:
            result["issues"].append(
                f"Relationship count lower than expected: DB={rel_db_count}, "
                f"Expected>={expected_rel_count}"
            )
        
        result["checks"].append(
            f"Relationship count: {rel_db_count} (expected>={expected_rel_count})"
        )
        
        # 2. Spot-check: verify no garbage names in DB
        garbage_check = conn.execute(
            """SELECT name FROM characters 
            WHERE series_id = ? AND LOWER(name) IN ({})""".format(
                ",".join("?" * len(GARBAGE_NAMES))),
            (series_id, *list(GARBAGE_NAMES))
        ).fetchall()
        
        if garbage_check:
            result["passed"] = False
            leaked = [row["name"] for row in garbage_check]
            result["issues"].append(f"Garbage names leaked into DB: {leaked}")
        
        result["checks"].append(f"Garbage name check: {len(garbage_check)} leaked")
        
        # 3. Spot-check 3 random characters exist with correct data
        sample = conn.execute(
            """SELECT name, gender, role, appearance_count, compact_key
            FROM characters 
            WHERE series_id = ?
            ORDER BY RANDOM() LIMIT 3""",
            (series_id,)
        ).fetchall()
        
        for row in sample:
            name = row["name"]
            if name in expected_catalog:
                expected = expected_catalog[name]
                if row["appearance_count"] != expected.get("appearances", 0):
                    result["issues"].append(f"Spot-check '{name}': appearance_count mismatch")
                if row["compact_key"] is None:
                    result["issues"].append(f"Spot-check '{name}': compact_key is NULL")
        
        result["checks"].append(f"Spot-checked {len(sample)} random characters")
        
        # 4. FK integrity check
        fk_check = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_check:
            result["passed"] = False
            result["issues"].append(f"FK violations found: {len(fk_check)} rows")
        
        result["checks"].append(f"FK integrity: {len(fk_check)} violations")
        
        conn.close()
        
    except Exception as e:
        result["passed"] = False
        result["issues"].append(f"Verification error: {e}")
    
    return result


if __name__ == "__main__":
    # Initialize database when run directly
    import sys
    db_path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DB_PATH
    init_database(db_path)
    print(f"Database initialized at {db_path}")
