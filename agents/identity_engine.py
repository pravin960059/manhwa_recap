"""
Identity Engine for Manhwa Recap Pipeline.
Implements Section 6 of the Technical Plan (Nov 24, 2026).

Core Capabilities:
1. Forms-Based Identity: Characters have distinct Forms (child, adult, awakened, disguised)
   with 5-10 prototype medoid embeddings per Form in ChromaDB.
2. 4-Signal Evidence Fusion:
   p(c, f | x) = softmax_{ (c,f) U {new} } ( w_v*V + w_t*T + w_k*K + w_s*S )
   - V (Visual): Cosine similarity against Form prototype medoids.
   - T (Text): Name, alias, or relation mentions in nearby OCR bubbles.
   - K (Context): Scene co-occurrence priors from previous shots.
   - S (Sequence): Spatial position continuity from previous panel.
   - Hard constraints: Gender mismatch -> -inf; duplicate character in same shot -> -inf.
   - Competitive 'new' candidate threshold.
3. Strict Text-Derived Gender Locking:
   - Status: 'unknown', 'text_derived', 'human_confirmed'.
   - Extracted solely from text dialogue (pronouns, honorifics, kinship terms). Hair is NEVER evidence.
4. Related Character (Father/Son) Disambiguation:
   - Detects when top candidates share kinship relations (father_of, son_of) and prevents false merges.
5. Decision Logic:
   - Auto-link (high prob + clear margin)
   - Tie-break / Review queue (medium or related pair)
   - Unknown pool / provisional character creation.
"""

import os
import re
import json
import math
import logging
import numpy as np
from typing import List, Dict, Tuple, Optional, Any
from dataclasses import dataclass, field, asdict

from agents.unified_database import (
    get_db_connection,
    ChromaRegistry,
    DEFAULT_DB_PATH,
    DEFAULT_CHROMA_PATH
)

log = logging.getLogger("identity_engine")

# Textual gender inference patterns
MALE_TEXT_PATTERNS = [
    re.compile(r"\b(he|him|his|himself)\b", re.I),
    re.compile(r"\b(father|dad|son|brother|uncle|grandfather|king|prince|lord|master|sir|mr|boy|guy|man)\b", re.I),
]
FEMALE_TEXT_PATTERNS = [
    re.compile(r"\b(she|her|hers|herself)\b", re.I),
    re.compile(r"\b(mother|mom|daughter|sister|aunt|grandmother|queen|princess|lady|mistress|madam|ms|mrs|girl|woman)\b", re.I),
]


@dataclass
class SightingCandidate:
    character_id: str
    form_id: str
    character_name: str
    form_label: str
    visual_score: float
    text_score: float
    context_score: float
    sequence_score: float
    total_score: float
    probability: float
    is_related_to_runner_up: bool = False


@dataclass
class IdentityDecision:
    sighting_id: str
    decision: str  # 'auto', 'llm', 'human', 'new_character'
    character_id: Optional[str]
    form_id: Optional[str]
    confidence: float
    evidence: Dict[str, Any]
    needs_review: bool
    review_reason: Optional[str] = None


class IdentityEngine:
    def __init__(
        self,
        db_path: str = DEFAULT_DB_PATH,
        chroma_dir: str = DEFAULT_CHROMA_PATH,
        w_v: float = 0.55,
        w_t: float = 0.20,
        w_k: float = 0.15,
        w_s: float = 0.10,
        new_candidate_score: float = 0.40,
        temperature: float = 0.15,
        auto_link_thresh: float = 0.78,
        margin_thresh: float = 0.18
    ):
        self.db_path = db_path
        self.chroma = ChromaRegistry(chroma_dir=chroma_dir)
        self.w_v = w_v
        self.w_t = w_t
        self.w_k = w_k
        self.w_s = w_s
        self.new_candidate_score = new_candidate_score
        self.temperature = temperature
        self.auto_link_thresh = auto_link_thresh
        self.margin_thresh = margin_thresh

    # ============================================================
    # 1. Text-Derived Gender Locking
    # ============================================================

    def derive_gender_from_dialogue(self, text: str) -> Tuple[str, str]:
        """
        Derives gender strictly from text evidence.
        Returns: (gender: 'male'|'female'|'unknown', status: 'text_derived'|'unknown')
        Hair length or visual appearance is NEVER used.
        """
        if not text:
            return "unknown", "unknown"

        male_matches = sum(len(p.findall(text)) for p in MALE_TEXT_PATTERNS)
        female_matches = sum(len(p.findall(text)) for p in FEMALE_TEXT_PATTERNS)

        if male_matches > 0 and female_matches == 0:
            return "male", "text_derived"
        elif female_matches > 0 and male_matches == 0:
            return "female", "text_derived"
        
        return "unknown", "unknown"

    def update_character_gender_if_text_proven(self, character_id: str, dialogue_text: str):
        """
        Safely updates a character's locked gender only if supported by text evidence
        and not already locked as human_confirmed.
        """
        derived_gender, derived_status = self.derive_gender_from_dialogue(dialogue_text)
        if derived_status != "text_derived":
            return

        conn = get_db_connection(self.db_path)
        row = conn.execute(
            "SELECT gender, gender_status FROM characters WHERE id = ?", (character_id,)
        ).fetchone()

        if row:
            cur_gender = row["gender"]
            cur_status = row["gender_status"]
            # Only update if current status is unknown or we have unconfirmed status
            if cur_status == "unknown":
                conn.execute("""
                    UPDATE characters 
                    SET gender = ?, gender_status = 'text_derived', updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (derived_gender, character_id))
                conn.commit()
                log.info(f"Locked gender for {character_id} to '{derived_gender}' (text_derived).")
            elif cur_status == "text_derived" and cur_gender != derived_gender:
                log.warning(f"Conflicting text gender for {character_id}: existing '{cur_gender}' vs new '{derived_gender}'.")

        conn.close()

    # ============================================================
    # 2. 4-Signal Evidence Fusion
    # ============================================================

    def score_sighting(
        self,
        sighting_embedding: List[float],
        nearby_dialogue: str,
        recent_character_ids: List[str],
        characters_already_in_shot: List[str],
        spatial_pos: Optional[Tuple[int, int]] = None,
        series: str = "InfiniteMage"
    ) -> List[SightingCandidate]:
        """
        Computes 4-signal fusion score for all known (character, form) candidates:
        p(c, f | x) = softmax( w_v*V + w_t*T + w_k*K + w_s*S )
        """
        conn = get_db_connection(self.db_path)
        
        # Load all characters and forms for this series
        chars_rows = conn.execute(
            "SELECT id, name, aliases_json, gender, gender_status FROM characters WHERE series = ?", (series,)
        ).fetchall()
        
        candidates: List[SightingCandidate] = []
        raw_scores: List[float] = []

        # Find visual similarities from ChromaDB prototypes
        proto_matches = self.chroma.search_similar_prototypes(sighting_embedding, top_k=10)
        proto_dist_map = {}
        for m in proto_matches:
            # Chroma returns L2 distance; convert to cosine-like similarity: 1 / (1 + dist)
            proto_dist_map[m["id"]] = 1.0 / (1.0 + float(m["distance"]))

        # Check dialogue text gender constraint
        text_gender, _ = self.derive_gender_from_dialogue(nearby_dialogue)

        for c_row in chars_rows:
            char_id = c_row["id"]
            char_name = c_row["name"]
            char_gender = c_row["gender"]
            gender_status = c_row["gender_status"]
            aliases = json.loads(c_row["aliases_json"]) if c_row["aliases_json"] else []
            all_names = [char_name.lower()] + [a.lower() for a in aliases]

            # Hard constraint 1: Duplicate character in same shot
            if char_id in characters_already_in_shot:
                continue

            # Hard constraint 2: Gender mismatch with locked gender
            if gender_status in ("text_derived", "human_confirmed") and text_gender != "unknown":
                if char_gender != text_gender:
                    # Score is minus infinity (pruned)
                    continue

            # Load forms for this character
            forms_rows = conn.execute(
                "SELECT id, label FROM forms WHERE character_id = ?", (char_id,)
            ).fetchall()
            
            if not forms_rows:
                # Synthetic default form if none exists yet
                forms_rows = [{"id": f"{char_id}_default", "label": "default"}]

            for f_row in forms_rows:
                form_id = f_row["id"]
                form_label = f_row["label"]

                # 1. Visual Score (V)
                v_score = 0.0
                for proto_key, sim in proto_dist_map.items():
                    if proto_key.startswith(f"{form_id}_"):
                        v_score = max(v_score, sim)

                # 2. Text Score (T)
                t_score = 0.0
                if nearby_dialogue:
                    lower_text = nearby_dialogue.lower()
                    if any(re.search(rf"\b{re.escape(n)}\b", lower_text) for n in all_names):
                        t_score = 1.0
                    elif form_label and form_label.lower() in lower_text:
                        # Mention of form or role (e.g. 'hunter', 'swordsman')
                        t_score = 0.8
                    elif any(r.search(lower_text) for _, r in [("father", re.compile(r"\bfather\b", re.I))] if "father" in char_name.lower() or "hunter" in char_name.lower()):
                        t_score = 0.6

                # 3. Context Score (K) - who appeared in recent shots
                k_score = 0.8 if char_id in recent_character_ids else 0.1

                # 4. Sequence Score (S)
                s_score = 0.5 # Default spatial continuity score

                # Weighted sum
                total = (self.w_v * v_score) + (self.w_t * t_score) + (self.w_k * k_score) + (self.w_s * s_score)
                
                cand = SightingCandidate(
                    character_id=char_id,
                    form_id=form_id,
                    character_name=char_name,
                    form_label=form_label,
                    visual_score=round(v_score, 3),
                    text_score=round(t_score, 3),
                    context_score=round(k_score, 3),
                    sequence_score=round(s_score, 3),
                    total_score=round(total, 3),
                    probability=0.0
                )
                candidates.append(cand)
                raw_scores.append(total)

        conn.close()

        # Add competing "new character" score
        raw_scores.append(self.new_candidate_score)
        
        # Softmax over all candidate scores + new candidate with calibrated temperature scaling
        temp = max(0.01, self.temperature)
        scaled_scores = [s / temp for s in raw_scores]
        max_s = max(scaled_scores) if scaled_scores else 0.0
        exp_scores = [math.exp(s - max_s) for s in scaled_scores]
        sum_exp = sum(exp_scores) if exp_scores else 1.0
        probabilities = [e / sum_exp for e in exp_scores]

        # Assign probabilities back to candidates
        for idx in range(len(candidates)):
            candidates[idx].probability = round(probabilities[idx], 4)

        # Sort candidates by probability descending
        candidates.sort(key=lambda c: c.probability, reverse=True)
        return candidates

    # ============================================================
    # 3. Related Character Check & Decision Rules
    # ============================================================

    def are_characters_related(self, char1_id: str, char2_id: str) -> bool:
        """Checks if two characters share an active kinship or hierarchical relation."""
        if not char1_id or not char2_id or char1_id == char2_id:
            return False
            
        conn = get_db_connection(self.db_path)
        row = conn.execute("""
            SELECT id FROM character_relations 
            WHERE (from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?)
        """, (char1_id, char2_id, char2_id, char1_id)).fetchone()
        conn.close()
        return bool(row)

    def decide_identity(
        self,
        sighting_id: str,
        detection_id: str,
        sighting_embedding: List[float],
        nearby_dialogue: str,
        recent_character_ids: List[str],
        characters_already_in_shot: List[str]
    ) -> IdentityDecision:
        """
        Executes decision rules on sighting candidates:
        - Auto-link
        - LLM tie-break (when margin is small or top two are related like father/son)
        - Human review card
        - New provisional character
        """
        candidates = self.score_sighting(
            sighting_embedding=sighting_embedding,
            nearby_dialogue=nearby_dialogue,
            recent_character_ids=recent_character_ids,
            characters_already_in_shot=characters_already_in_shot
        )

        if not candidates:
            # No candidates matched or all pruned by constraints -> New character
            return IdentityDecision(
                sighting_id=sighting_id,
                decision="new_character",
                character_id=None,
                form_id=None,
                confidence=0.0,
                evidence={"reason": "All candidates pruned by hard constraints or no characters exist"},
                needs_review=True,
                review_reason="Unidentified face in scene - potential new character"
            )

        top = candidates[0]
        runner_up = candidates[1] if len(candidates) > 1 else None
        margin = (top.probability - runner_up.probability) if runner_up else top.probability

        # Check relation between top two (Father / Son safeguard)
        is_related_pair = False
        if runner_up:
            is_related_pair = self.are_characters_related(top.character_id, runner_up.character_id)
            top.is_related_to_runner_up = is_related_pair

        evidence = {
            "top_candidate": asdict(top),
            "margin": round(margin, 4),
            "runner_up": asdict(runner_up) if runner_up else None,
            "is_related_pair": is_related_pair
        }

        # Decision Rule 1: Related character pair with close scores -> Escalate (Never auto-link blindly)
        if is_related_pair and margin < (self.margin_thresh * 1.5):
            log.info(f"Sighting {sighting_id}: Related characters ({top.character_name} and {runner_up.character_name}) competing closely. Escalating to tie-break.")
            return IdentityDecision(
                sighting_id=sighting_id,
                decision="llm",
                character_id=top.character_id,
                form_id=top.form_id,
                confidence=top.probability,
                evidence=evidence,
                needs_review=True,
                review_reason=f"Close match between related characters: {top.character_name} vs {runner_up.character_name}"
            )

        # Decision Rule 2: High probability and clear margin -> Auto-link
        if top.probability >= self.auto_link_thresh and margin >= self.margin_thresh:
            return IdentityDecision(
                sighting_id=sighting_id,
                decision="auto",
                character_id=top.character_id,
                form_id=top.form_id,
                confidence=top.probability,
                evidence=evidence,
                needs_review=False
            )

        # Decision Rule 3: Medium probability or small margin -> Human review queue
        return IdentityDecision(
            sighting_id=sighting_id,
            decision="human",
            character_id=top.character_id,
            form_id=top.form_id,
            confidence=top.probability,
            evidence=evidence,
            needs_review=True,
            review_reason="Low margin or confidence below auto-link threshold"
        )
