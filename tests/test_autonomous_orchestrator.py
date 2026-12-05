"""
End-to-End Integration Test for Phase 5 & 6:
AutonomousOrchestrator running Vertical 9:16 (1080x1920) with Page Triage,
100% Inked-Row Coverage, Dynamic Captions (.ass + .srt), and Chain Count Gate.
"""

import os
import json
import shutil
import tempfile
import subprocess
import pytest
import cv2
import numpy as np

from agents.autonomous_orchestrator import AutonomousOrchestrator


@pytest.fixture
def orch_env():
    temp_dir = tempfile.mkdtemp()
    db_path = os.path.join(temp_dir, "orch.db")
    drop_dir = os.path.join(temp_dir, "drop")
    work_dir = os.path.join(temp_dir, "work")
    os.makedirs(drop_dir)

    # Page 1: Credits banner (skipped)
    cred = np.full((400, 800, 3), 20, dtype=np.uint8)
    cv2.putText(cred, "ASURA", (200, 200), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (240, 240, 240), 3)
    cv2.imwrite(os.path.join(drop_dir, "page_1.png"), cred)

    # Page 2 & 3: Story strip with rich panel artwork cut across a panel
    rng = np.random.default_rng(42)
    strip = np.full((2200, 800, 3), 255, dtype=np.uint8)
    cv2.rectangle(strip, (40, 50), (760, 1250), (160, 200, 220), -1)
    cv2.rectangle(strip, (40, 50), (760, 1250), (10, 10, 10), 4)
    cv2.rectangle(strip, (40, 1350), (760, 2120), (210, 190, 170), -1)
    cv2.rectangle(strip, (40, 1350), (760, 2120), (10, 10, 10), 4)
    for _ in range(40):
        cx, cy = int(rng.integers(80, 720)), int(rng.integers(100, 1200))
        cv2.circle(strip, (cx, cy), int(rng.integers(15, 45)), (int(rng.integers(20, 180)), 70, 150), -1)
    for _ in range(40):
        cx, cy = int(rng.integers(80, 720)), int(rng.integers(1380, 2080))
        cv2.circle(strip, (cx, cy), int(rng.integers(15, 45)), (40, int(rng.integers(20, 180)), 120), -1)
    cv2.imwrite(os.path.join(drop_dir, "page_2.png"), strip[:1000, :])
    cv2.imwrite(os.path.join(drop_dir, "page_3.png"), strip[1000:, :])

    yield {"dir": temp_dir, "db": db_path, "drop": drop_dir, "work": work_dir}
    shutil.rmtree(temp_dir, ignore_errors=True)


def test_autonomous_orchestrator_vertical_9_16(orch_env):
    orch = AutonomousOrchestrator(db_path=orch_env["db"], profile_aspect="9:16", fps=24)
    # Disable OCR auto-init inside triage so test runs deterministically offline
    orch.triager.use_ocr = False
    orch.triager._ocr = False

    res = orch.run_chapter(
        series="InfiniteMage",
        chapter_number=0,
        source_path=orch_env["drop"],
        chapter_work_dir=orch_env["work"],
        expected_pages=3,
        allow_incomplete=False,
        ocr_overrides={
            1: "Asura Scans Translator Proofreader Discord https://asuracomic.net",
            2: "The boy stepped forward.",
            3: ""
        },
        burn_captions=True
    )

    assert res["coverage"]["skipped_pages"] == 1
    assert res["coverage"]["kept_pages"] == 2
    assert res["coverage"]["inked_row_coverage_pct"] == 100.0
    assert res["chain_counts"]["shots"] == res["chain_counts"]["clips"] >= 2
    assert os.path.exists(res["ass_path"])
    assert os.path.exists(res["srt_path"])
    assert os.path.exists(res["coverage_report_path"])
    assert os.path.exists(res["output_mp4"])

    # Verify 1080x1920 vertical dimensions via ffprobe
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "json", res["output_mp4"]
    ], capture_output=True, text=True, check=True)
    stream = json.loads(probe.stdout)["streams"][0]
    assert stream["width"] == 1080
    assert stream["height"] == 1920
