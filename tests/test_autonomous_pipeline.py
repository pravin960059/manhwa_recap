"""
Comprehensive unit tests for the Autonomous Manhwa Recap Pipeline components:
- Unified Database & ChromaDB Registry
- Virtual Camera (Smootherstep, Log-space interpolation, Smoothness QA)
- Script Verifier (Gender/pronoun checks, Pacing, Fallback templates)
- Crop Validator (Subject safety, clipping prevention, panel merging)
- Stage Runner (Idempotency, Jobs table state transitions)
"""

import os
import shutil
import tempfile
import numpy as np
import pytest

from agents.unified_database import init_registry, get_db_connection, ChromaRegistry
from agents.virtual_camera import (
    smootherstep,
    interpolate_camera_window,
    check_camera_smoothness,
    render_camera_frame,
    plan_camera_path
)
from agents.script_verifier import ScriptVerifier, VerifierReport
from agents.crop_validator import (
    BoundingBox,
    CropCandidate,
    validate_and_refine_crops
)
from agents.stage_runner import StageRunner


@pytest.fixture
def temp_dir():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


# ============================================================
# 1. Unified Database Tests
# ============================================================

def test_unified_database_initialization(temp_dir):
    db_path = os.path.join(temp_dir, "test_registry.db")
    conn = init_registry(db_path)
    assert conn is not None

    tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    expected_tables = [
        "chapters", "shots", "detections", "texts",
        "characters", "forms", "sightings", "character_relations", "facts",
        "scripts", "audio_clips", "render_clips",
        "jobs", "review_items", "runs"
    ]
    for table in expected_tables:
        assert table in tables, f"Missing expected table {table}"

    conn.close()


def test_chroma_registry(temp_dir):
    chroma_dir = os.path.join(temp_dir, "chroma")
    cr = ChromaRegistry(chroma_dir=chroma_dir)
    
    # Test adding sighting embedding
    embedding = [0.1] * 128
    cr.add_sighting_embedding(
        sighting_id="sight_001",
        embedding=embedding,
        metadata={"character_id": "char_kai", "form_id": "form_kai_child", "chapter_id": "ch1"}
    )
    
    # Test update and search form prototypes
    proto_embeddings = [[0.1] * 128, [0.12] * 128]
    cr.update_form_prototypes("form_kai_child", proto_embeddings, "char_kai")
    
    matches = cr.search_similar_prototypes(embedding, top_k=2)
    assert len(matches) > 0
    assert matches[0]["metadata"]["character_id"] == "char_kai"


# ============================================================
# 2. Virtual Camera Tests
# ============================================================

def test_smootherstep_properties():
    assert smootherstep(0.0) == 0.0
    assert smootherstep(1.0) == 1.0
    assert 0.49 < smootherstep(0.5) < 0.51
    # Check monotonic increase
    vals = [smootherstep(t / 20.0) for t in range(21)]
    for i in range(len(vals) - 1):
        assert vals[i] <= vals[i+1]


def test_camera_window_interpolation():
    start = (0.0, 0.0, 1000.0, 562.5)
    end = (100.0, 50.0, 800.0, 450.0)
    
    # Midpoint
    mid = interpolate_camera_window(start, end, 0.5)
    assert len(mid) == 4
    # Width should be strictly between 800 and 1000
    assert 800.0 < mid[2] < 1000.0


def test_camera_smoothness_check():
    start = (0.0, 0.0, 1000.0, 562.5)
    end = (100.0, 50.0, 800.0, 450.0)
    
    # Generate smooth 30 fps trajectory over 3 seconds
    total_frames = 90
    trajectory = [interpolate_camera_window(start, end, i / (total_frames - 1)) for i in range(total_frames)]
    
    is_smooth, peak_pos, peak_scale = check_camera_smoothness(trajectory, fps=30.0)
    assert is_smooth is True
    assert peak_pos < 1200.0


def test_render_camera_frame():
    # Synthetic source image
    src_img = np.zeros((1080, 1920, 3), dtype=np.uint8)
    src_img[:, :] = (100, 150, 200) # fill with color
    
    window = (100.0, 100.0, 1280.0, 720.0)
    out_frame = render_camera_frame(src_img, window, out_w=1920, out_h=1080)
    
    assert out_frame.shape == (1080, 1920, 3)
    assert out_frame[540, 960, 0] > 0


# ============================================================
# 3. Script Verifier Tests
# ============================================================

def test_script_verifier_gender_consistency():
    known_chars = {
        "shirone": {
            "name": "Shirone",
            "gender": "male",
            "gender_status": "human_confirmed",
            "aliases": ["young mage"]
        },
        "arian": {
            "name": "Arian",
            "gender": "female",
            "gender_status": "human_confirmed",
            "aliases": ["lady arian"]
        }
    }
    verifier = ScriptVerifier(known_characters=known_chars)
    
    # Valid line: Shirone (male) with 'he'
    report_valid = verifier.verify_line(
        narration="Shirone looked at the magical book. He could feel the power surging.",
        subject_names_present=["Shirone"],
        planned_duration_s=5.0
    )
    assert report_valid.passed is True
    assert len(report_valid.errors) == 0

    # Invalid line: Shirone with 'she' (contradiction)
    report_invalid = verifier.verify_line(
        narration="Shirone looked around cautiously. She held the crystal close.",
        subject_names_present=["Shirone"],
        planned_duration_s=5.0
    )
    assert report_invalid.passed is False
    assert any("Gender contradiction" in err for err in report_invalid.errors)


def test_script_verifier_pacing():
    known_chars = {"shirone": {"name": "Shirone", "gender": "male", "gender_status": "human_confirmed"}}
    verifier = ScriptVerifier(known_characters=known_chars, max_words_per_second=2.5)
    
    # 20 words for a 2-second shot -> 10 words/second -> FAIL
    long_narration = "Shirone ran across the vast landscape while summoning an immense fireball that illuminated the midnight skies above the ancient magical kingdom."
    report = verifier.verify_line(
        narration=long_narration,
        subject_names_present=["Shirone"],
        planned_duration_s=2.0
    )
    assert report.passed is False
    assert any("Pacing violation" in err for err in report.errors)


def test_script_verifier_safe_fallback():
    known_chars = {"shirone": {"name": "Shirone", "gender": "male", "gender_status": "human_confirmed"}}
    verifier = ScriptVerifier(known_characters=known_chars)
    
    fallback = verifier.generate_safe_fallback(["Shirone"], action_summary="Reading the ancient tome")
    assert "Shirone" in fallback
    assert "Reading the ancient tome" in fallback or "reading the ancient tome" in fallback


# ============================================================
# 4. Crop Validator Tests
# ============================================================

def test_crop_validator_no_clipping():
    crops = [
        CropCandidate(idx=1, x=0, y=0, w=800, h=600),
        CropCandidate(idx=2, x=0, y=650, w=800, h=600)
    ]
    # Subject safely inside crop 1
    subjects = [
        BoundingBox(x=100, y=100, w=150, h=300, kind="character")
    ]
    refined = validate_and_refine_crops(crops, subjects, image_width=800, image_height=1300)
    assert len(refined) == 2
    assert refined[0].status == "valid"


def test_crop_validator_merges_spanning_character():
    # Two panels with a character that spans the boundary between y=580 and y=680
    crops = [
        CropCandidate(idx=1, x=0, y=0, w=800, h=600),
        CropCandidate(idx=2, x=0, y=620, w=800, h=600)
    ]
    spanning_subj = BoundingBox(x=200, y=550, w=200, h=200, kind="character") # spans across y=600-620
    
    refined = validate_and_refine_crops(crops, [spanning_subj], image_width=800, image_height=1300)
    # Both crops should be merged into a single shot to avoid cutting the character
    assert len(refined) == 1
    assert 1 in refined[0].merged_indices and 2 in refined[0].merged_indices


# ============================================================
# 5. Stage Runner Tests
# ============================================================

def test_stage_runner_lifecycle(temp_dir):
    db_path = os.path.join(temp_dir, "pipeline.db")
    init_registry(db_path)
    
    # Insert chapter
    conn = get_db_connection(db_path)
    conn.execute(
        "INSERT INTO chapters (id, series, number, source_hash, width_px) VALUES ('ch_1', 'InfiniteMage', 1, 'hash123', 800)"
    )
    conn.commit()
    conn.close()
    
    runner = StageRunner(db_path=db_path)
    
    execution_counter = 0
    def sample_stage_handler(input_data):
        nonlocal execution_counter
        execution_counter += 1
        return {"data": "processed_output"}

    # 1. First execution -> Should run and pass
    res1 = runner.execute_stage("ch_1", "perception", {"pages": 5}, sample_stage_handler)
    assert res1["status"] == "passed"
    assert execution_counter == 1

    # 2. Re-execution with same input data -> Idempotent skip
    res2 = runner.execute_stage("ch_1", "perception", {"pages": 5}, sample_stage_handler)
    assert res2["status"] == "passed"
    assert res2.get("cached") is True
    assert execution_counter == 1 # Handler was NOT called again
