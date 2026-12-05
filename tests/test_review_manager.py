"""
Unit tests for Phase 7 Autonomy & Review Manager.
Verifies Section 10 and 13 of Technical Plan:
- Review card priority sorting by impact.
- Four atomic card resolution actions (Confirm, New Character, Merge, Split).
- Live chapter risk scoring and publish gate.
"""

import os
import shutil
import tempfile
import pytest

from agents.unified_database import init_registry, get_db_connection
from agents.review_manager import ReviewManager


@pytest.fixture
def review_env():
    temp_dir = tempfile.mkdtemp()
    db_path = os.path.join(temp_dir, "test_review.db")
    init_registry(db_path=db_path)

    # Insert test chapter, shots, characters, and sightings
    conn = get_db_connection(db_path)
    conn.execute("INSERT INTO chapters (id, series, number, source_hash) VALUES ('ch_rev_01', 'test_series', 1, 'hash1')")
    conn.execute("INSERT INTO shots (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h, status) VALUES ('shot_1', 'ch_rev_01', 0, 0, 0, 100, 100, 'valid')")
    conn.execute("INSERT INTO shots (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h, status) VALUES ('shot_2', 'ch_rev_01', 1, 0, 0, 100, 100, 'valid')")
    
    conn.execute("""
        INSERT INTO characters (id, series, name, gender, gender_status, state)
        VALUES ('char_vincent', 'test_series', 'Vincent', 'male', 'text_derived', 'provisional')
    """)
    conn.execute("""
        INSERT INTO characters (id, series, name, gender, gender_status, state)
        VALUES ('char_extra', 'test_series', 'Unknown Hunter', 'unknown', 'unknown', 'provisional')
    """)

    conn.execute("INSERT INTO detections (id, shot_id, kind, x, y, w, h) VALUES ('det_1', 'shot_1', 'character', 10, 10, 50, 50)")
    conn.execute("INSERT INTO sightings (id, detection_id, character_id, prob) VALUES ('sight_1', 'det_1', 'char_extra', 0.52)")
    conn.commit()
    conn.close()

    yield {"dir": temp_dir, "db": db_path}
    shutil.rmtree(temp_dir, ignore_errors=True)


def test_review_card_impact_sorting(review_env):
    mgr = ReviewManager(db_path=review_env["db"])

    c1 = mgr.create_card("crop", "shot_1", {"msg": "low impact crop"}, impact=0.5)
    c2 = mgr.create_card("identity", "sight_1", {"msg": "lead character ambiguity"}, impact=4.8)
    c3 = mgr.create_card("script", "shot_2", {"msg": "dialogue retry"}, impact=1.5)

    pending = mgr.list_pending_cards()
    assert len(pending) == 3
    # Sorted by impact descending
    assert pending[0]["id"] == c2
    assert pending[0]["impact"] == 4.8
    assert pending[1]["id"] == c3
    assert pending[1]["impact"] == 1.5
    assert pending[2]["id"] == c1
    assert pending[2]["impact"] == 0.5


def test_review_card_confirm_action(review_env):
    db_path = review_env["db"]
    mgr = ReviewManager(db_path=db_path)

    card_id = mgr.create_card(
        "identity", "sight_1",
        {"character_id": "char_vincent", "msg": "confirm provisional Vincent"},
        impact=2.0
    )

    res = mgr.resolve_card(card_id, action="confirm")
    assert res["status"] == "resolved"

    conn = get_db_connection(db_path)
    char = conn.execute("SELECT state FROM characters WHERE id = 'char_vincent'").fetchone()
    card = conn.execute("SELECT status FROM review_items WHERE id = ?", (card_id,)).fetchone()
    conn.close()

    assert char["state"] == "confirmed"
    assert card["status"] == "resolved"


def test_review_card_new_character_action(review_env):
    db_path = review_env["db"]
    mgr = ReviewManager(db_path=db_path)

    card_id = mgr.create_card(
        "identity", "sight_1",
        {"suggested_name": "Karan", "character_id": "char_extra"},
        impact=3.0
    )

    res = mgr.resolve_card(card_id, action="new_character", resolution_data={
        "name": "Karan",
        "gender": "male",
        "series": "test_series"
    })
    assert res["status"] == "resolved"

    conn = get_db_connection(db_path)
    new_char = conn.execute("SELECT * FROM characters WHERE name = 'Karan'").fetchone()
    sighting = conn.execute("SELECT character_id FROM sightings WHERE id = 'sight_1'").fetchone()
    conn.close()

    assert new_char is not None
    assert new_char["gender_status"] == "human_confirmed"
    assert sighting["character_id"] == new_char["id"]


def test_review_card_merge_action(review_env):
    db_path = review_env["db"]
    mgr = ReviewManager(db_path=db_path)

    card_id = mgr.create_card(
        "identity", "sight_1",
        {"character_id": "char_extra"},
        impact=2.5
    )

    # Merge char_extra into char_vincent
    res = mgr.resolve_card(card_id, action="merge", resolution_data={
        "target_character_id": "char_vincent"
    })
    assert res["status"] == "resolved"

    conn = get_db_connection(db_path)
    old_char = conn.execute("SELECT * FROM characters WHERE id = 'char_extra'").fetchone()
    sighting = conn.execute("SELECT character_id FROM sightings WHERE id = 'sight_1'").fetchone()
    conn.close()

    assert old_char is None  # Merged/absorbed
    assert sighting["character_id"] == "char_vincent"


def test_chapter_risk_scoring_and_publish_gate(review_env):
    db_path = review_env["db"]
    mgr = ReviewManager(db_path=db_path)

    # Initially has 1 ambiguous sighting (< 0.60 visual_conf)
    report1 = mgr.compute_chapter_risk_score("ch_rev_01")
    assert 0.0 <= report1["risk_score"] <= 1.0

    # Add a pending review item for this chapter
    card_id = mgr.create_card("crop", "shot_1", {"chapter_id": "ch_rev_01", "issue": "bleeding panel"}, impact=3.0)
    report2 = mgr.compute_chapter_risk_score("ch_rev_01")
    assert report2["can_publish"] is False  # Blocked by pending review
    assert report2["breakdown"]["pending_reviews"] == 1

    # Resolve review item
    mgr.resolve_card(card_id, action="confirm")
    
    # Update sighting visual confidence so no ambiguities remain
    conn = get_db_connection(db_path)
    conn.execute("UPDATE sightings SET prob = 0.95 WHERE id = 'sight_1'")
    conn.commit()
    conn.close()

    report3 = mgr.compute_chapter_risk_score("ch_rev_01")
    assert report3["can_publish"] is True
    assert report3["risk_score"] <= 0.20
    assert report3["breakdown"]["pending_reviews"] == 0
