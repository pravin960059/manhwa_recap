"""
Unified SQLite + ChromaDB Registry for Manhwa Recap Pipeline.
Implements the exact schema from Section 12 of the Technical Plan (Nov 24, 2026).

Tables:
- chapters, shots, detections, texts
- characters, forms, sightings, character_relations, facts
- scripts, audio_clips, render_clips
- jobs, review_items, runs

ChromaDB Collections:
- sightings_emb: face+body concatenated vectors per sighting
- form_prototypes: medoid vectors per Form
"""

import os
import json
import sqlite3
import hashlib
import logging
from typing import Dict, List, Optional, Any, Tuple
from contextlib import contextmanager

log = logging.getLogger("unified_database")

DEFAULT_DB_PATH = os.path.join("workspace", "registry.db")
DEFAULT_CHROMA_PATH = os.path.join("workspace", "chroma_db")


def get_db_connection(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Create SQLite connection with foreign keys and WAL mode enabled."""
    os.makedirs(os.path.dirname(db_path) if os.path.dirname(db_path) else ".", exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def db_transaction(db_path: str = DEFAULT_DB_PATH):
    """Context manager for atomic database transactions with rollback on error."""
    conn = get_db_connection(db_path)
    try:
        conn.execute("BEGIN TRANSACTION")
        yield conn
        conn.execute("COMMIT")
    except Exception as e:
        conn.execute("ROLLBACK")
        log.error(f"Transaction failed, rolled back: {e}")
        raise
    finally:
        conn.close()


UNIFIED_SCHEMA_SQL = """
-- 1. Source and structure
CREATE TABLE IF NOT EXISTS chapters (
    id TEXT PRIMARY KEY,
    series TEXT NOT NULL,
    number INTEGER NOT NULL,
    source_hash TEXT NOT NULL,
    width_px INTEGER,
    import_method TEXT DEFAULT 'drop_folder',
    expected_pages INTEGER,
    status TEXT DEFAULT 'pending' CHECK(status IN ('pending', 'running', 'passed', 'needs_review', 'failed')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(series, number)
);

CREATE TABLE IF NOT EXISTS pages (
    id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    path TEXT NOT NULL,
    working_path TEXT,
    width INTEGER,
    height INTEGER,
    phash TEXT,
    kind TEXT DEFAULT 'unknown' CHECK(kind IN ('story', 'poster', 'credits', 'ad', 'end_card', 'blank', 'duplicate', 'unknown')),
    kind_conf REAL DEFAULT 0.0,
    decided_by TEXT DEFAULT 'auto' CHECK(decided_by IN ('auto', 'llm', 'human')),
    reason TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(chapter_id, idx)
);

CREATE TABLE IF NOT EXISTS boilerplate_bank (
    phash TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('poster', 'credits', 'ad', 'end_card', 'blank')),
    series TEXT DEFAULT '',
    approved_by TEXT DEFAULT 'human',
    sample_path TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS shots (
    id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    crop_x INTEGER NOT NULL,
    crop_y INTEGER NOT NULL,
    crop_w INTEGER NOT NULL,
    crop_h INTEGER NOT NULL,
    crop_conf REAL DEFAULT 1.0,
    merged_from TEXT, -- JSON array of original panel indices if merged
    layout TEXT DEFAULT 'full_frame',
    page_first INTEGER,
    page_last INTEGER,
    importance REAL DEFAULT 0.5,
    status TEXT DEFAULT 'valid' CHECK(status IN ('valid', 'needs_review', 'rejected')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(chapter_id, idx)
);

CREATE TABLE IF NOT EXISTS overlays (
    id TEXT PRIMARY KEY,
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('caption', 'name_tag', 'dialogue_card', 'progress', 'scene_chip', 'title_card')),
    text TEXT NOT NULL,
    anchor_json TEXT DEFAULT '{}',
    start_s REAL DEFAULT 0.0,
    end_s REAL DEFAULT 0.0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS detections (
    id TEXT PRIMARY KEY,
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('character', 'text', 'panel', 'face', 'body')),
    x INTEGER NOT NULL,
    y INTEGER NOT NULL,
    w INTEGER NOT NULL,
    h INTEGER NOT NULL,
    conf REAL DEFAULT 1.0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS texts (
    id TEXT PRIMARY KEY,
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    detection_id TEXT REFERENCES detections(id) ON DELETE SET NULL,
    ocr_text TEXT NOT NULL,
    speaker_candidate_id TEXT, -- references characters(id)
    speaker_conf REAL DEFAULT 0.0,
    order_idx INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. Identity registry
CREATE TABLE IF NOT EXISTS characters (
    id TEXT PRIMARY KEY,
    series TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases_json TEXT DEFAULT '[]',
    gender TEXT DEFAULT 'unknown' CHECK(gender IN ('male', 'female', 'nonbinary', 'unknown')),
    gender_status TEXT DEFAULT 'unknown' CHECK(gender_status IN ('unknown', 'text_derived', 'human_confirmed')),
    voice_recipe_json TEXT DEFAULT '{}',
    first_chapter_id TEXT REFERENCES chapters(id) ON DELETE SET NULL,
    state TEXT DEFAULT 'provisional' CHECK(state IN ('provisional', 'confirmed')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(series, name)
);

CREATE TABLE IF NOT EXISTS forms (
    id TEXT PRIMARY KEY,
    character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    label TEXT NOT NULL, -- e.g. 'child', 'adult', 'awakened', 'disguised'
    age_band TEXT,
    notes TEXT,
    valid_from_shot_id TEXT REFERENCES shots(id) ON DELETE SET NULL,
    valid_to_shot_id TEXT REFERENCES shots(id) ON DELETE SET NULL,
    derived_from_form_id TEXT REFERENCES forms(id) ON DELETE SET NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sightings (
    id TEXT PRIMARY KEY,
    detection_id TEXT NOT NULL REFERENCES detections(id) ON DELETE CASCADE,
    character_id TEXT REFERENCES characters(id) ON DELETE SET NULL,
    form_id TEXT REFERENCES forms(id) ON DELETE SET NULL,
    prob REAL DEFAULT 0.0,
    evidence_json TEXT DEFAULT '{}',
    decided_by TEXT DEFAULT 'auto' CHECK(decided_by IN ('auto', 'llm', 'human')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS character_relations (
    id TEXT PRIMARY KEY,
    from_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    to_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    relation TEXT NOT NULL, -- e.g. 'father_of', 'rival_of', 'ally_of', 'subordinate_of'
    valid_from_shot_id TEXT REFERENCES shots(id) ON DELETE SET NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(from_id, to_id, relation)
);

CREATE TABLE IF NOT EXISTS facts (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL, -- character_id or entity string
    predicate TEXT NOT NULL,  -- e.g. 'unlocked_spell', 'knows_secret', 'defeated'
    object TEXT NOT NULL,
    source_shot_id TEXT REFERENCES shots(id) ON DELETE SET NULL,
    valid_from_shot_id TEXT REFERENCES shots(id) ON DELETE SET NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 3. Script, audio, video
CREATE TABLE IF NOT EXISTS scripts (
    id TEXT PRIMARY KEY,
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    version INTEGER DEFAULT 1,
    facts_json TEXT DEFAULT '[]',
    narration TEXT NOT NULL,
    verifier_report_json TEXT DEFAULT '{}',
    status TEXT DEFAULT 'pending' CHECK(status IN ('pending', 'passed', 'needs_review', 'rejected')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(shot_id, version)
);

CREATE TABLE IF NOT EXISTS audio_clips (
    id TEXT PRIMARY KEY,
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    text_hash TEXT NOT NULL,
    voice_id TEXT NOT NULL,
    path TEXT NOT NULL,
    duration_s REAL NOT NULL,
    qa_json TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(shot_id, text_hash, voice_id)
);

CREATE TABLE IF NOT EXISTS render_clips (
    id TEXT PRIMARY KEY,
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    input_hash TEXT NOT NULL,
    profile TEXT DEFAULT 'standard' CHECK(profile IN ('preview', 'standard', 'ultra')),
    path TEXT NOT NULL,
    qa_json TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(shot_id, input_hash, profile)
);

-- 4. Orchestration and review
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    stage TEXT NOT NULL CHECK(stage IN ('ingest', 'perception', 'identity', 'story', 'audio', 'render', 'publish')),
    input_hash TEXT NOT NULL,
    status TEXT DEFAULT 'queued' CHECK(status IN ('queued', 'running', 'passed', 'retryable_failure', 'needs_review', 'final_failure')),
    attempts INTEGER DEFAULT 0,
    error TEXT,
    started_at TIMESTAMP,
    finished_at TIMESTAMP,
    UNIQUE(chapter_id, stage, input_hash)
);

CREATE TABLE IF NOT EXISTS review_items (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('crop', 'identity', 'script', 'audio', 'camera', 'weekly', 'page', 'coverage', 'layout')),
    ref_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    impact REAL DEFAULT 1.0,
    status TEXT DEFAULT 'pending' CHECK(status IN ('pending', 'resolved', 'ignored')),
    resolution_json TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    resolved_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    report_json TEXT NOT NULL,
    model_versions_json TEXT DEFAULT '{}',
    prompt_versions_json TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Indexes for lightning fast lookups
CREATE INDEX IF NOT EXISTS idx_shots_chapter ON shots(chapter_id, idx);
CREATE INDEX IF NOT EXISTS idx_detections_shot ON detections(shot_id);
CREATE INDEX IF NOT EXISTS idx_texts_shot ON texts(shot_id);
CREATE INDEX IF NOT EXISTS idx_sightings_character ON sightings(character_id);
CREATE INDEX IF NOT EXISTS idx_sightings_detection ON sightings(detection_id);
CREATE INDEX IF NOT EXISTS idx_forms_character ON forms(character_id);
CREATE INDEX IF NOT EXISTS idx_relations_from ON character_relations(from_id);
CREATE INDEX IF NOT EXISTS idx_facts_subject ON facts(subject_id);
CREATE INDEX IF NOT EXISTS idx_scripts_shot ON scripts(shot_id);
CREATE INDEX IF NOT EXISTS idx_jobs_chapter_stage ON jobs(chapter_id, stage, status);
CREATE INDEX IF NOT EXISTS idx_review_items_status ON review_items(status, impact DESC);
CREATE INDEX IF NOT EXISTS idx_pages_chapter ON pages(chapter_id, idx);
CREATE INDEX IF NOT EXISTS idx_overlays_shot ON overlays(shot_id);
"""


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Idempotently add new columns to existing SQLite databases."""
    migrations = {
        "chapters": [
            ("import_method", "TEXT DEFAULT 'drop_folder'"),
            ("expected_pages", "INTEGER"),
        ],
        "shots": [
            ("layout", "TEXT DEFAULT 'full_frame'"),
            ("page_first", "INTEGER"),
            ("page_last", "INTEGER"),
            ("importance", "REAL DEFAULT 0.5"),
        ],
    }
    for table, cols in migrations.items():
        existing = {
            row["name"]
            for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for col_name, col_def in cols:
            if col_name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


def init_registry(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Initialize the full unified SQLite schema."""
    conn = get_db_connection(db_path)
    conn.executescript(UNIFIED_SCHEMA_SQL)
    _migrate_schema(conn)
    conn.commit()
    log.info(f"Initialized Unified Registry database at {db_path}")
    return conn


class ChromaRegistry:
    """
    Manages vector embeddings for Sightings and Form Prototypes using ChromaDB.
    Two collections:
    1. sightings_emb: face+body concatenated embeddings per sighting
    2. form_prototypes: 5-10 prototype medoids per Form
    """
    def __init__(self, chroma_dir: str = DEFAULT_CHROMA_PATH):
        self.chroma_dir = chroma_dir
        os.makedirs(chroma_dir, exist_ok=True)
        self._client = None
        self._sightings_col = None
        self._prototypes_col = None

    def _get_client(self):
        if self._client is None:
            import chromadb
            self._client = chromadb.PersistentClient(path=self.chroma_dir)
            self._sightings_col = self._client.get_or_create_collection(
                name="sightings_emb",
                metadata={"description": "Face+body concatenated sighting embeddings"}
            )
            self._prototypes_col = self._client.get_or_create_collection(
                name="form_prototypes",
                metadata={"description": "Medoid prototype vectors per character Form"}
            )
        return self._client

    @property
    def sightings_collection(self):
        self._get_client()
        return self._sightings_col

    @property
    def prototypes_collection(self):
        self._get_client()
        return self._prototypes_col

    def add_sighting_embedding(self, sighting_id: str, embedding: List[float], metadata: Dict[str, Any]):
        """Record a sighting vector with character_id, form_id, chapter_id metadata."""
        col = self.sightings_collection
        col.upsert(
            ids=[sighting_id],
            embeddings=[embedding],
            metadatas=[metadata]
        )

    def search_similar_prototypes(self, embedding: List[float], top_k: int = 5) -> List[Dict[str, Any]]:
        """Query prototype vectors for candidate matching."""
        col = self.prototypes_collection
        res = col.query(
            query_embeddings=[embedding],
            n_results=top_k
        )
        matches = []
        if res and res["ids"] and len(res["ids"][0]) > 0:
            for i in range(len(res["ids"][0])):
                matches.append({
                    "id": res["ids"][0][i],
                    "distance": res["distances"][0][i] if "distances" in res and res["distances"] else 0.0,
                    "metadata": res["metadatas"][0][i] if "metadatas" in res and res["metadatas"] else {}
                })
        return matches

    def update_form_prototypes(self, form_id: str, prototype_embeddings: List[List[float]], character_id: str):
        """Update the 5-10 prototype embeddings for a given Form."""
        col = self.prototypes_collection
        ids = [f"{form_id}_proto_{i}" for i in range(len(prototype_embeddings))]
        metas = [{"form_id": form_id, "character_id": character_id, "proto_idx": i} for i in range(len(prototype_embeddings))]
        col.upsert(
            ids=ids,
            embeddings=prototype_embeddings,
            metadatas=metas
        )


def compute_hash(data: Any) -> str:
    """Compute deterministic SHA-256 hash for versioning and caching."""
    if isinstance(data, (dict, list)):
        serialized = json.dumps(data, sort_keys=True)
    elif isinstance(data, str):
        serialized = data
    elif isinstance(data, bytes):
        return hashlib.sha256(data).hexdigest()
    else:
        serialized = str(data)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
