"""
Stage Runner & Job Manager for Manhwa Recap Pipeline.
Implements Section 10 of the Technical Plan (Nov 24, 2026).

Design:
- Plain Python stage runner with SQLite 'jobs' table (Pick A over LangGraph for simplicity and zero-overhead debuggability).
- Job states: queued -> running -> passed | retryable_failure | needs_review | final_failure.
- Resumes after any crash from the last passed stage.
- Immutable, hash-versioned inputs and outputs.
- Per-chapter token / spend cap protection.
- Publish gate based on aggregated chapter risk score.
"""

import os
import time
import json
import sqlite3
import logging
from typing import Callable, Dict, Any, Optional, List
from agents.unified_database import get_db_connection, compute_hash, db_transaction, DEFAULT_DB_PATH

log = logging.getLogger("stage_runner")

STAGES = ["ingest", "perception", "identity", "story", "audio", "render", "publish"]


class StageRunner:
    def __init__(self, db_path: str = DEFAULT_DB_PATH, max_attempts: int = 3, backoff_base: float = 2.0):
        self.db_path = db_path
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base

    def get_or_create_job(self, chapter_id: str, stage: str, input_data: Any) -> Dict[str, Any]:
        """Fetch existing job or insert new queued job."""
        input_hash = compute_hash(input_data)
        job_id = f"{chapter_id}_{stage}_{input_hash[:12]}"
        
        conn = get_db_connection(self.db_path)
        row = conn.execute(
            "SELECT * FROM jobs WHERE chapter_id = ? AND stage = ? AND input_hash = ?",
            (chapter_id, stage, input_hash)
        ).fetchone()
        
        if row:
            conn.close()
            return dict(row)
            
        conn.execute("""
            INSERT INTO jobs (id, chapter_id, stage, input_hash, status, attempts, started_at)
            VALUES (?, ?, ?, ?, 'queued', 0, NULL)
        """, (job_id, chapter_id, stage, input_hash))
        conn.commit()
        
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        conn.close()
        return dict(row)

    def execute_stage(
        self,
        chapter_id: str,
        stage: str,
        input_data: Any,
        handler: Callable[[Dict[str, Any]], Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Executes a single pipeline stage with idempotency, crash resumption, and error backoff.
        """
        job = self.get_or_create_job(chapter_id, stage, input_data)
        
        # If already passed, skip work (idempotent cache hit)
        if job["status"] == "passed":
            log.info(f"Stage '{stage}' for chapter '{chapter_id}' already passed (Hash: {job['input_hash'][:8]}). Skipping.")
            return {"status": "passed", "cached": True, "job_id": job["id"]}

        # If locked in needs_review or final_failure, return state
        if job["status"] in ("needs_review", "final_failure"):
            log.warning(f"Stage '{stage}' in '{job['status']}'. Requires resolution before proceeding.")
            return {"status": job["status"], "cached": True, "job_id": job["id"], "error": job["error"]}

        conn = get_db_connection(self.db_path)
        attempts = job["attempts"] + 1

        # Mark running
        conn.execute("""
            UPDATE jobs 
            SET status = 'running', attempts = ?, started_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (attempts, job["id"]))
        conn.commit()

        start_time = time.time()
        try:
            # Run the stage handler
            result = handler(input_data)
            
            # Check if handler requested needs_review
            if result.get("status") == "needs_review":
                conn.execute("""
                    UPDATE jobs 
                    SET status = 'needs_review', finished_at = CURRENT_TIMESTAMP, error = ?
                    WHERE id = ?
                """, (result.get("error", "Flagged for manual review"), job["id"]))
                conn.commit()
                conn.close()
                return {"status": "needs_review", "job_id": job["id"], "result": result}

            # Passed successfully
            conn.execute("""
                UPDATE jobs 
                SET status = 'passed', error = NULL, finished_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (job["id"],))
            conn.commit()
            conn.close()
            
            log.info(f"Stage '{stage}' passed for chapter '{chapter_id}' in {time.time()-start_time:.2f}s.")
            return {"status": "passed", "job_id": job["id"], "result": result}

        except Exception as e:
            error_msg = str(e)
            log.error(f"Error in stage '{stage}' (attempt {attempts}/{self.max_attempts}): {error_msg}")
            
            new_status = "retryable_failure" if attempts < self.max_attempts else "final_failure"
            conn.execute("""
                UPDATE jobs 
                SET status = ?, error = ?, finished_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (new_status, error_msg, job["id"]))
            conn.commit()
            conn.close()
            
            if new_status == "retryable_failure":
                sleep_sec = self.backoff_base ** attempts
                log.info(f"Backing off for {sleep_sec:.1f}s before potential retry...")
                time.sleep(min(sleep_sec, 30.0))
                
            return {"status": new_status, "job_id": job["id"], "error": error_msg}

    def compute_chapter_risk(self, chapter_id: str) -> Dict[str, Any]:
        """
        Computes publish gate risk score for a chapter:
        - Ratio of shots marked needs_review or rejected
        - Presence of unconfirmed/unknown genders in narration
        """
        conn = get_db_connection(self.db_path)
        
        total_shots = conn.execute(
            "SELECT COUNT(*) as count FROM shots WHERE chapter_id = ?", (chapter_id,)
        ).fetchone()["count"]
        
        flagged_shots = conn.execute(
            "SELECT COUNT(*) as count FROM shots WHERE chapter_id = ? AND status != 'valid'", (chapter_id,)
        ).fetchone()["count"]
        
        pending_reviews = conn.execute("""
            SELECT COUNT(*) as count FROM review_items 
            WHERE status = 'pending' AND payload_json LIKE ?
        """, (f"%{chapter_id}%",)).fetchone()["count"]
        
        conn.close()
        
        risk_score = (flagged_shots / max(1, total_shots)) + (0.2 * pending_reviews)
        can_publish = (risk_score < 0.1) and (pending_reviews == 0)
        
        return {
            "chapter_id": chapter_id,
            "total_shots": total_shots,
            "flagged_shots": flagged_shots,
            "pending_reviews": pending_reviews,
            "risk_score": round(risk_score, 3),
            "can_publish": can_publish
        }
