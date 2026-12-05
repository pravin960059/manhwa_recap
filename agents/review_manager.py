"""
Human Review & Autonomy Manager for Manhwa Recap Pipeline.
Implements Section 10 and 13 of the Technical Plan (Nov 24, 2026).

Key Functions:
1. Impact-Sorted Review Cards:
   - Cards created for ambiguous identity (margin <= 0.15), crop adjustments, script fallbacks.
   - Ranked by downstream impact score (appearances * screen time).
2. Four Atomic Actions:
   - CONFIRM: Locks provisional character / crop assignment as confirmed.
   - NEW_CHARACTER: Disentangles sighting into a brand new character record.
   - MERGE: Consolidates two provisional character entities into a canonical character.
   - SPLIT: Divides multi-character shot sightings.
3. Chapter Risk Scoring & Publish Gate:
   - Computes live chapter risk R in [0, 1].
   - If R <= 0.20 and 0 pending reviews: Auto-publish allowed.
   - If R > 0.20: Pipeline halts at publish gate until cards are resolved.
"""

import os
import json
import logging
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field, asdict

from agents.unified_database import get_db_connection, compute_hash, DEFAULT_DB_PATH

log = logging.getLogger("review_manager")


@dataclass
class ReviewCard:
    id: str
    kind: str  # 'identity', 'crop', 'script', 'audio', 'camera'
    ref_id: str
    payload: Dict[str, Any]
    impact: float = 1.0
    status: str = "pending"
    resolution: Dict[str, Any] = field(default_factory=dict)
    created_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ReviewManager:
    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path

    def create_card(
        self,
        kind: str,
        ref_id: str,
        payload: Dict[str, Any],
        impact: float = 1.0
    ) -> str:
        """
        Creates a review item card indexed by impact for priority triage.
        """
        card_id = f"rev_{kind[:4]}_{compute_hash(ref_id + json.dumps(payload, sort_keys=True))[:10]}"
        conn = get_db_connection(self.db_path)
        conn.execute("""
            INSERT OR REPLACE INTO review_items (id, kind, ref_id, payload_json, impact, status)
            VALUES (?, ?, ?, ?, ?, 'pending')
        """, (card_id, kind, ref_id, json.dumps(payload), float(impact)))
        conn.commit()
        conn.close()
        return card_id

    def list_pending_cards(self, limit: int = 50) -> List[Dict[str, Any]]:
        """
        Returns pending review cards sorted by impact descending.
        """
        conn = get_db_connection(self.db_path)
        rows = conn.execute("""
            SELECT id, kind, ref_id, payload_json, impact, status, created_at
            FROM review_items
            WHERE status = 'pending'
            ORDER BY impact DESC, created_at ASC
            LIMIT ?
        """, (limit,)).fetchall()
        conn.close()

        cards = []
        for r in rows:
            cards.append({
                "id": r["id"],
                "kind": r["kind"],
                "ref_id": r["ref_id"],
                "payload": json.loads(r["payload_json"]) if r["payload_json"] else {},
                "impact": float(r["impact"]),
                "status": r["status"],
                "created_at": r["created_at"]
            })
        return cards

    def resolve_card(
        self,
        card_id: str,
        action: str,  # 'confirm', 'new_character', 'merge', 'split'
        resolution_data: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Executes resolution action and updates database state.
        """
        resolution_data = resolution_data or {}
        conn = get_db_connection(self.db_path)

        card = conn.execute(
            "SELECT * FROM review_items WHERE id = ?", (card_id,)
        ).fetchone()

        if not card:
            conn.close()
            raise ValueError(f"Review card {card_id} not found.")

        kind = card["kind"]
        ref_id = card["ref_id"]
        payload = json.loads(card["payload_json"]) if card["payload_json"] else {}

        if action == "confirm":
            if kind == "identity":
                # Confirm provisional character assignment
                char_id = payload.get("character_id")
                if char_id:
                    conn.execute("UPDATE characters SET state = 'confirmed' WHERE id = ?", (char_id,))
            elif kind == "crop":
                # Confirm crop window
                conn.execute("UPDATE shots SET status = 'valid' WHERE id = ?", (ref_id,))
            elif kind == "page":
                conn.execute(
                    "UPDATE pages SET kind = 'story', decided_by = 'human', reason = 'Human confirmed story' WHERE id = ?",
                    (ref_id,)
                )

        elif action == "skip_boilerplate" and kind == "page":
            skip_kind = resolution_data.get("page_kind", "credits")
            if skip_kind not in ("poster", "credits", "ad", "end_card", "blank"):
                skip_kind = "credits"
            page_row = conn.execute("SELECT phash, path FROM pages WHERE id = ?", (ref_id,)).fetchone()
            conn.execute(
                "UPDATE pages SET kind = ?, decided_by = 'human', reason = 'Human marked boilerplate' WHERE id = ?",
                (skip_kind, ref_id)
            )
            if page_row and page_row["phash"]:
                conn.execute("""
                    INSERT OR REPLACE INTO boilerplate_bank (phash, kind, approved_by, sample_path)
                    VALUES (?, ?, 'human', ?)
                """, (page_row["phash"], skip_kind, page_row["path"]))

        elif action == "new_character":
            # Disentangle sighting into brand new character
            new_name = resolution_data.get("name") or payload.get("suggested_name") or f"Character_{ref_id[:6]}"
            new_gender = resolution_data.get("gender", "unknown")
            gender_status = "human_confirmed" if new_gender != "unknown" else "unknown"
            series = resolution_data.get("series", "default_series")
            new_id = f"char_{compute_hash(series + new_name)[:10]}"

            conn.execute("""
                INSERT OR IGNORE INTO characters (id, series, name, gender, gender_status, state)
                VALUES (?, ?, ?, ?, ?, 'confirmed')
            """, (new_id, series, new_name, new_gender, gender_status))

            # Reassign sighting if ref_id is sighting
            conn.execute("UPDATE sightings SET character_id = ? WHERE id = ?", (new_id, ref_id))

        elif action == "merge":
            # Merge source character into target canonical character
            target_char_id = resolution_data.get("target_character_id")
            source_char_id = payload.get("character_id")
            if target_char_id and source_char_id:
                # Reassign all sightings
                conn.execute(
                    "UPDATE sightings SET character_id = ? WHERE character_id = ?",
                    (target_char_id, source_char_id)
                )
                # Mark source character as alias/absorbed
                conn.execute("DELETE FROM characters WHERE id = ?", (source_char_id,))

        elif action == "split":
            # Mark shot for re-detection / split
            conn.execute("UPDATE shots SET status = 'needs_review' WHERE id = ?", (ref_id,))

        # Update card status to resolved
        resolution_record = {
            "action": action,
            "data": resolution_data,
            "resolved_by": "user"
        }
        conn.execute("""
            UPDATE review_items
            SET status = 'resolved', resolution_json = ?, resolved_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (json.dumps(resolution_record), card_id))

        conn.commit()
        conn.close()

        return {
            "card_id": card_id,
            "status": "resolved",
            "action": action,
            "resolution": resolution_record
        }

    def compute_chapter_risk_score(self, chapter_id: str) -> Dict[str, Any]:
        """
        Section 10 Publish Gate Risk Model:
        R = 0.40 * (flagged_shots / total_shots)
          + 0.35 * (ambiguous_sightings / total_sightings)
          + 0.25 * (unresolved_review_items / 10.0 capped at 1.0)
        
        Gate:
        Can publish if R <= 0.20 and pending_reviews == 0.
        """
        conn = get_db_connection(self.db_path)

        total_shots = conn.execute(
            "SELECT COUNT(*) as c FROM shots WHERE chapter_id = ?", (chapter_id,)
        ).fetchone()["c"]

        flagged_shots = conn.execute(
            "SELECT COUNT(*) as c FROM shots WHERE chapter_id = ? AND status != 'valid'", (chapter_id,)
        ).fetchone()["c"]

        total_sightings = conn.execute("""
            SELECT COUNT(*) as c FROM sightings s
            JOIN detections d ON s.detection_id = d.id
            JOIN shots sh ON d.shot_id = sh.id
            WHERE sh.chapter_id = ?
        """, (chapter_id,)).fetchone()["c"]

        ambiguous_sightings = conn.execute("""
            SELECT COUNT(*) as c FROM sightings s
            JOIN detections d ON s.detection_id = d.id
            JOIN shots sh ON d.shot_id = sh.id
            WHERE sh.chapter_id = ? AND (s.character_id IS NULL OR s.prob < 0.60)
        """, (chapter_id,)).fetchone()["c"]

        pending_reviews = conn.execute("""
            SELECT COUNT(*) as c FROM review_items
            WHERE status = 'pending' AND payload_json LIKE ?
        """, (f"%{chapter_id}%",)).fetchone()["c"]

        conn.close()

        shot_risk = (flagged_shots / max(1, total_shots))
        sighting_risk = (ambiguous_sightings / max(1, total_sightings))
        review_risk = min(1.0, pending_reviews / 5.0)

        risk_score = round(0.40 * shot_risk + 0.35 * sighting_risk + 0.25 * review_risk, 3)
        can_publish = bool(risk_score <= 0.20 and pending_reviews == 0)

        return {
            "chapter_id": chapter_id,
            "risk_score": risk_score,
            "can_publish": can_publish,
            "breakdown": {
                "total_shots": total_shots,
                "flagged_shots": flagged_shots,
                "total_sightings": total_sightings,
                "ambiguous_sightings": ambiguous_sightings,
                "pending_reviews": pending_reviews
            }
        }
