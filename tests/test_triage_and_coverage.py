"""
Unit & Synthetic Tests for Phase 2, 3, and 4:
- 5-Signal Page Triage & Boilerplate Bank (agents/page_triage.py)
- Strip Stitching, Boundary Protection & 100% Inked-Row Coverage (agents/strip_coverage.py)
"""

import os
import shutil
import tempfile
import pytest
import cv2
import numpy as np

from agents.unified_database import init_registry, get_db_connection
from agents.ingest_engine import ChapterIngester
from agents.page_triage import PageTriager
from agents.strip_coverage import stitch_story_pages, slice_strip_with_coverage


@pytest.fixture
def triage_env():
    temp_dir = tempfile.mkdtemp()
    db_path = os.path.join(temp_dir, "triage_test.db")
    init_registry(db_path=db_path)
    yield {"dir": temp_dir, "db": db_path}
    shutil.rmtree(temp_dir, ignore_errors=True)


def _make_story_page(path: str, w: int = 800, h: int = 1200, seed: int = 1):
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 255, dtype=np.uint8)
    # Draw 2 distinct comic panels with rich art
    for py1, py2 in [(40, 520), (580, 1140)]:
        cv2.rectangle(img, (30, py1), (w - 30, py2), (220, 220, 235), -1)
        cv2.rectangle(img, (30, py1), (w - 30, py2), (20, 20, 20), 4)
        # Draw textured art shapes inside panel
        for _ in range(25):
            cx, cy = int(rng.integers(60, w - 60)), int(rng.integers(py1 + 30, py2 - 30))
            cv2.circle(img, (cx, cy), int(rng.integers(15, 45)), (int(rng.integers(30, 180)), 80, 140), -1)
    cv2.imwrite(path, img)


def _make_banner_page(path: str, w: int = 800, h: int = 500, label: str = "ASURA SCANS"):
    img = np.full((h, w, 3), 25, dtype=np.uint8)
    cv2.putText(img, label, (120, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (240, 240, 240), 4)
    cv2.imwrite(path, img)


def test_triage_recall_first_and_boilerplate_bank(triage_env):
    temp_dir = triage_env["dir"]
    db_path = triage_env["db"]
    drop_dir = os.path.join(temp_dir, "ch1_drop")
    work_dir = os.path.join(temp_dir, "ch1_work")
    os.makedirs(drop_dir)

    # Page 1: Credits banner
    _make_banner_page(os.path.join(drop_dir, "page_01.png"), w=800, h=450, label="ASURA SCANS")
    # Page 2: Text-only prologue (flat background, narrative prose) -> MUST BE KEPT
    _make_banner_page(os.path.join(drop_dir, "page_02.png"), w=800, h=1200, label="Prologue")
    # Page 3: Story art page
    _make_story_page(os.path.join(drop_dir, "page_03.png"), w=800, h=1200, seed=10)
    # Page 4: Story art page
    _make_story_page(os.path.join(drop_dir, "page_04.png"), w=800, h=1200, seed=20)
    # Page 5: End credits banner
    _make_banner_page(os.path.join(drop_dir, "page_05.png"), w=800, h=450, label="JOIN US")

    ingester = ChapterIngester(db_path=db_path)
    ingest_res = ingester.ingest("InfiniteMage", 1, drop_dir, work_dir)
    assert ingest_res.page_count == 5

    triager = PageTriager(db_path=db_path, use_ocr=False)
    ocr_overrides = {
        1: "Asura Scans Translator Proofreader Discord https://asuracomic.net",
        2: "Long ago, before the founding of the magic towers, a boy gazed at the stars and wondered if space itself had limits.",
        3: "Watch out Shirone!",
        4: "",
        5: "Join us on Discord and support us on Patreon! Next chapter coming soon."
    }
    report = triager.triage_chapter(ingest_res.chapter_id, ocr_overrides=ocr_overrides)

    by_idx = {r["idx"]: r for r in report["pages"]}
    assert by_idx[1]["kind"] in ("credits", "ad")
    assert by_idx[2]["kind"] == "story"  # Text-only prologue preserved!
    assert by_idx[3]["kind"] == "story"
    assert by_idx[4]["kind"] == "story"
    assert by_idx[5]["kind"] in ("credits", "ad")

    # Learn Page 1 into boilerplate bank and verify next chapter auto-skips it without OCR
    conn = get_db_connection(db_path)
    p1_phash = conn.execute("SELECT phash FROM pages WHERE id = ?", (f"{ingest_res.chapter_id}_p0001",)).fetchone()["phash"]
    conn.close()
    triager.add_to_boilerplate_bank(p1_phash, "credits", series="InfiniteMage")

    drop2 = os.path.join(temp_dir, "ch2_drop")
    work2 = os.path.join(temp_dir, "ch2_work")
    os.makedirs(drop2)
    shutil.copy(os.path.join(drop_dir, "page_01.png"), os.path.join(drop2, "page_01.png"))
    _make_story_page(os.path.join(drop2, "page_02.png"), w=800, h=1200, seed=30)

    ing2 = ingester.ingest("InfiniteMage", 2, drop2, work2)
    rep2 = triager.triage_chapter(ing2.chapter_id, ocr_overrides={1: "", 2: ""})
    assert rep2["pages"][0]["kind"] == "credits"
    assert rep2["pages"][1]["kind"] == "story"


def test_strip_stitching_boundary_protection_and_coverage(triage_env):
    temp_dir = triage_env["dir"]
    db_path = triage_env["db"]
    panels_dir = os.path.join(temp_dir, "panels")

    # Build a synthetic 2400px tall strip with 2 panels, and slice it RIGHT THROUGH Panel 1!
    full = np.full((2400, 800, 3), 255, dtype=np.uint8)
    # Panel 1: y=50..1100 (crosses the cut at y=600!)
    cv2.rectangle(full, (40, 50), (760, 1100), (180, 210, 230), -1)
    cv2.rectangle(full, (40, 50), (760, 1100), (10, 10, 10), 4)
    cv2.circle(full, (400, 600), 120, (50, 90, 200), -1)
    # Gutter: y=1100..1200 (white)
    # Solid black band: y=1200..1550 (350px > max_gutter_h=260 -> must be kept as hold shot!)
    cv2.rectangle(full, (0, 1200), (800, 1550), (5, 5, 5), -1)
    # Gutter: y=1550..1620 (white)
    # Panel 2: y=1620..2320
    cv2.rectangle(full, (40, 1620), (760, 2320), (200, 230, 180), -1)
    cv2.rectangle(full, (40, 1620), (760, 2320), (10, 10, 10), 4)

    p1_path = os.path.join(temp_dir, "cut_p1.png")
    p2_path = os.path.join(temp_dir, "cut_p2.png")
    cv2.imwrite(p1_path, full[:600, :])
    cv2.imwrite(p2_path, full[600:, :])

    pages = [
        {"id": "p1", "idx": 1, "path": p1_path, "working_path": p1_path},
        {"id": "p2", "idx": 2, "path": p2_path, "working_path": p2_path},
    ]

    stitched, spans, protected = stitch_story_pages(pages, target_width=800)
    assert stitched.shape == (2400, 800, 3)
    assert 600 in protected  # Boundary at y=600 carries ink on both sides!

    shots, cov = slice_strip_with_coverage(
        stitched, spans, protected, output_panels_dir=panels_dir,
        chapter_id="test_ch0", detect_subjects=False
    )

    assert cov.passed is True
    assert cov.inked_row_coverage_pct == 100.0
    assert cov.boundary_crossings_protected == 1
    # Panel 1 (spanning y=50..1100 across boundary 600) stayed whole in shot 1!
    assert shots[0]["crop_y"] <= 55 and (shots[0]["crop_y"] + shots[0]["crop_h"]) >= 1095
    assert shots[0]["page_first"] == 1 and shots[0]["page_last"] == 2
    # Solid black band (350px) was preserved as a shot, not dropped!
    assert len(shots) >= 3
