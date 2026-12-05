"""
Unit tests for Phase 4 Identity Engine.
Verifies:
- Text-derived gender locking (never guesses from hair/visuals)
- 4-signal evidence fusion (Visual, Text, Context, Sequence)
- Hard constraint pruning (locked gender mismatch -> -inf; duplicate character in same panel -> -inf)
- Father-Son relative pair protection (escalation on close margin)
- Decision rules (auto-link, review queue, new character)
"""

import os
import shutil
import tempfile
import pytest

from agents.unified_database import init_registry, get_db_connection
from agents.identity_engine import IdentityEngine, SightingCandidate, IdentityDecision


@pytest.fixture
def temp_env():
    d = tempfile.mkdtemp()
    db_path = os.path.join(d, "test_identity.db")
    chroma_dir = os.path.join(d, "chroma")
    init_registry(db_path)
    
    # Populate initial characters, forms, and relations
    conn = get_db_connection(db_path)
    # 1. Shirone (male, child form and awakened form)
    conn.execute("""
        INSERT INTO characters (id, series, name, gender, gender_status, state)
        VALUES ('char_shirone', 'InfiniteMage', 'Shirone', 'male', 'human_confirmed', 'confirmed')
    """)
    conn.execute("""
        INSERT INTO forms (id, character_id, label)
        VALUES ('form_shirone_child', 'char_shirone', 'child')
    """)
    conn.execute("""
        INSERT INTO forms (id, character_id, label, derived_from_form_id)
        VALUES ('form_shirone_awakened', 'char_shirone', 'awakened', 'form_shirone_child')
    """)

    # 2. Vincent (male, father of Shirone)
    conn.execute("""
        INSERT INTO characters (id, series, name, gender, gender_status, state)
        VALUES ('char_vincent', 'InfiniteMage', 'Vincent', 'male', 'human_confirmed', 'confirmed')
    """)
    conn.execute("""
        INSERT INTO forms (id, character_id, label)
        VALUES ('form_vincent_hunter', 'char_vincent', 'hunter')
    """)

    # 3. Lady Arian (female)
    conn.execute("""
        INSERT INTO characters (id, series, name, gender, gender_status, state)
        VALUES ('char_arian', 'InfiniteMage', 'Arian', 'female', 'human_confirmed', 'confirmed')
    """)
    conn.execute("""
        INSERT INTO forms (id, character_id, label)
        VALUES ('form_arian_noble', 'char_arian', 'noble')
    """)

    # Kinship relation: Vincent is father_of Shirone
    conn.execute("""
        INSERT INTO character_relations (id, from_id, to_id, relation)
        VALUES ('rel_001', 'char_vincent', 'char_shirone', 'father_of')
    """)

    conn.commit()
    conn.close()

    engine = IdentityEngine(db_path=db_path, chroma_dir=chroma_dir)
    
    # Register dummy prototype vectors in Chroma
    # Shirone child prototype: [0.5, 0.5, ...]
    engine.chroma.update_form_prototypes(
        "form_shirone_child",
        [[0.5] * 128],
        "char_shirone"
    )
    # Vincent hunter prototype: [0.52, 0.48, ...]
    engine.chroma.update_form_prototypes(
        "form_vincent_hunter",
        [[0.52] * 128],
        "char_vincent"
    )
    # Arian noble prototype: [0.1, 0.9, ...]
    engine.chroma.update_form_prototypes(
        "form_arian_noble",
        [[0.1] * 128],
        "char_arian"
    )

    yield engine, db_path

    shutil.rmtree(d, ignore_errors=True)


def test_text_derived_gender_locking(temp_env):
    engine, db_path = temp_env

    # 1. Male pronouns / kinship words -> male, text_derived
    g1, s1 = engine.derive_gender_from_dialogue("His father walked into the room.")
    assert g1 == "male"
    assert s1 == "text_derived"

    # 2. Female pronouns / kinship words -> female, text_derived
    g2, s2 = engine.derive_gender_from_dialogue("Lady Arian smiled softly at her sister.")
    assert g2 == "female"
    assert s2 == "text_derived"

    # 3. Neutral text -> unknown (NEVER guesses from hair or visual look)
    g3, s3 = engine.derive_gender_from_dialogue("The magic spell illuminated the chamber.")
    assert g3 == "unknown"
    assert s3 == "unknown"


def test_gender_hard_constraint_prunes_mismatches(temp_env):
    engine, db_path = temp_env

    # Sighting embedding is close to Arian's prototype [0.1, 0.9, ...]
    emb = [0.1] * 128
    # BUT dialogue text specifically mentions "he/his"
    dialogue = "He stood by the window."

    candidates = engine.score_sighting(
        sighting_embedding=emb,
        nearby_dialogue=dialogue,
        recent_character_ids=[],
        characters_already_in_shot=[]
    )

    # Lady Arian is locked female. Because dialogue has text_gender='male',
    # Arian MUST be pruned by the hard constraint (score = -inf)
    candidate_ids = [c.character_id for c in candidates]
    assert "char_arian" not in candidate_ids, "Locked female character should be pruned on male text."


def test_duplicate_character_in_panel_pruned(temp_env):
    engine, db_path = temp_env
    emb = [0.5] * 128

    # If Shirone is ALREADY present in this panel
    candidates = engine.score_sighting(
        sighting_embedding=emb,
        nearby_dialogue="Shirone was surprised.",
        recent_character_ids=[],
        characters_already_in_shot=["char_shirone"] # Already in panel
    )

    # Shirone must not be selected again in the same shot
    candidate_ids = [c.character_id for c in candidates]
    assert "char_shirone" not in candidate_ids, "Character already in panel must be pruned."


def test_related_character_father_son_protection(temp_env):
    engine, db_path = temp_env
    
    # Sighting embedding is equidistant between Shirone and Vincent
    emb = [0.51] * 128

    decision = engine.decide_identity(
        sighting_id="sight_001",
        detection_id="det_001",
        sighting_embedding=emb,
        nearby_dialogue="Father and son stood side by side.",
        recent_character_ids=["char_shirone", "char_vincent"],
        characters_already_in_shot=[]
    )

    # Because Vincent and Shirone are related (father_of), and their scores are close,
    # the engine MUST NOT auto-link blindly; it must escalate (decision='llm' or 'human')
    assert decision.evidence.get("is_related_pair") is True
    assert decision.needs_review is True
    assert "related characters" in decision.review_reason.lower()


def test_clear_margin_auto_link(temp_env):
    engine, db_path = temp_env
    
    # Sighting clearly has Shirone's name in text and matching embedding
    emb = [0.5] * 128
    decision = engine.decide_identity(
        sighting_id="sight_002",
        detection_id="det_002",
        sighting_embedding=emb,
        nearby_dialogue="Shirone summoned a spatial sphere.",
        recent_character_ids=["char_shirone"],
        characters_already_in_shot=[]
    )

    assert decision.decision == "auto"
    assert decision.character_id == "char_shirone"
    assert decision.needs_review is False
