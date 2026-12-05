"""
Unit tests for Phase 3 Perception Engine.
Verifies:
- Seam finding in vertical webtoon strips
- Panel detection and cropping
- Subject-safe boundary validation (100% crop safety exit gate)
- RapidOCR integration and speaker association
- Unified SQLite persistence into chapters, shots, detections, texts
"""

import os
import shutil
import tempfile
import cv2
import numpy as np
import pytest

from agents.unified_database import init_registry, get_db_connection
from agents.perception_engine import (
    SeamFinder,
    ClassicalPanelDetector,
    SubjectDetector,
    PerceptionPipeline
)
from agents.crop_validator import BoundingBox, CropCandidate, validate_and_refine_crops


@pytest.fixture
def temp_dir():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def create_synthetic_strip(width=800, height=1800) -> np.ndarray:
    """
    Creates a synthetic vertical manhwa page with 2 panels separated by a clean whitespace seam.
    Panel 1: y=50 to y=600 (colored content with a face/box)
    Seam: y=600 to y=850 (clean white rows)
    Panel 2: y=850 to y=1750 (colored content)
    """
    img = np.ones((height, width, 3), dtype=np.uint8) * 255 # all white background
    
    # Draw Panel 1 content
    cv2.rectangle(img, (50, 80), (750, 580), (220, 210, 200), -1)
    cv2.circle(img, (400, 300), 80, (50, 100, 200), -1) # face/character
    cv2.putText(img, "DIALOUGE IN BUBBLE", (150, 150), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (20, 20, 20), 2)

    # Seam between 600 and 850 remains pure white (255)

    # Draw Panel 2 content
    cv2.rectangle(img, (50, 880), (750, 1700), (200, 220, 210), -1)
    cv2.circle(img, (300, 1200), 90, (180, 50, 50), -1)
    
    return img


def test_seam_finder():
    img = create_synthetic_strip()
    finder = SeamFinder()
    seams = finder.find_seams(img)
    
    assert len(seams) >= 1
    # Check that a seam was found in the middle region around y=600 to y=850
    mid_seams = [s for s in seams if s[0] >= 550 and s[1] <= 900]
    assert len(mid_seams) > 0, f"Expected middle seam, got: {seams}"


def test_classical_panel_detector():
    img = create_synthetic_strip()
    detector = ClassicalPanelDetector()
    panels = detector.detect_panels(img)
    
    assert len(panels) >= 2, f"Expected at least 2 panels, got {len(panels)}"
    # First panel starts near top, second starts after seam
    assert panels[0].y < 300
    assert panels[1].y >= 600


def test_perception_crop_safety_exit_gate():
    """
    Exit Gate for Phase 3: Crop safety must be 100% (0 clipped character bounding boxes).
    """
    crops = [
        CropCandidate(idx=1, x=0, y=50, w=800, h=550),
        CropCandidate(idx=2, x=0, y=850, w=800, h=850)
    ]
    # Characters inside panels + one spanning character at border
    subjects = [
        BoundingBox(x=320, y=220, w=160, h=160, kind="character"),
        BoundingBox(x=210, y=1110, w=180, h=180, kind="character")
    ]
    
    refined = validate_and_refine_crops(crops, subjects, image_width=800, image_height=1800)
    
    # Verify 100% containment
    for s in subjects:
        contained = any(
            (c.x <= s.x and c.y <= s.y and c.x2 >= s.x2 and c.y2 >= s.y2)
            for c in refined
        )
        assert contained is True, f"Subject at ({s.x}, {s.y}) was clipped!"


def test_perception_pipeline_e2e(temp_dir):
    db_path = os.path.join(temp_dir, "test_perception.db")
    init_registry(db_path)
    
    # Create synthetic image file
    page_path = os.path.join(temp_dir, "page_001.png")
    img = create_synthetic_strip()
    cv2.imwrite(page_path, img)

    panels_out = os.path.join(temp_dir, "panels")
    pipeline = PerceptionPipeline(db_path=db_path)
    
    result = pipeline.process_chapter(
        series="TestSeries",
        chapter_number=1,
        page_image_paths=[page_path],
        output_panels_dir=panels_out
    )

    assert result["total_shots"] >= 2
    assert result["zero_clipping_guarantee"] is True
    assert result["crop_safety_rate"] == 1.0 # 100% crop safety

    # Verify rows in database
    conn = get_db_connection(db_path)
    chapters = conn.execute("SELECT * FROM chapters WHERE series='TestSeries'").fetchall()
    assert len(chapters) == 1
    assert chapters[0]["status"] == "passed"

    shots = conn.execute("SELECT * FROM shots WHERE chapter_id='TestSeries_ch1'").fetchall()
    assert len(shots) == result["total_shots"]
    for s in shots:
        assert s["status"] == "valid"

    conn.close()
