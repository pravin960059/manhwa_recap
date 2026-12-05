"""
Unit and regression tests for Phase 2 Golden Set Evaluation.
Verifies metrics computation, exit gate enforcement, and regression detection.
"""

import os
import json
import pytest
from evals.golden_eval import GoldenSetEvaluator, EvaluationReport

GOLDEN_SET_PATH = "evals/golden_set/golden_cases.json"


def test_golden_set_file_exists_and_valid():
    assert os.path.exists(GOLDEN_SET_PATH), "Golden set JSON file must exist"
    with open(GOLDEN_SET_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert "cases" in data
    assert len(data["cases"]) >= 5
    assert "characters" in data
    assert "vincent" in data["characters"]
    assert "shirone" in data["characters"]


def test_golden_evaluator_runs_and_passes_all_gates():
    evaluator = GoldenSetEvaluator(golden_set_path=GOLDEN_SET_PATH)
    report = evaluator.run_full_evaluation()

    assert isinstance(report, EvaluationReport)
    assert report.total_cases >= 5
    assert report.all_gates_passed is True

    # Check individual gate compliance
    assert report.metrics["crop_safety"].value == 100.0
    assert report.metrics["crop_safety"].passed is True

    assert report.metrics["identity_accuracy"].value >= 95.0
    assert report.metrics["identity_accuracy"].passed is True

    assert report.metrics["relative_pairs_accuracy"].value >= 95.0
    assert report.metrics["relative_pairs_accuracy"].passed is True

    assert report.metrics["gender_errors_in_script"].value == 0.0
    assert report.metrics["gender_errors_in_script"].passed is True

    assert report.metrics["camera_smoothness"].value == 100.0
    assert report.metrics["camera_smoothness"].passed is True


def test_golden_evaluator_detects_crop_regression(tmp_path):
    # Create corrupted case with unhandled clip
    with open(GOLDEN_SET_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Corrupt case 1 to have an impossible box extending outside image bounds
    data["cases"][0]["panel_dimensions"] = {"width": 800, "height": 600}
    # Subject extends way past panel width into 950 (beyond 800)
    data["cases"][0]["ground_truth_detections"].append({
        "kind": "character",
        "character_id": "shirone",
        "box": {"x": 750, "y": 100, "w": 200, "h": 200}
    })

    bad_path = str(tmp_path / "corrupted_cases.json")
    with open(bad_path, "w", encoding="utf-8") as f:
        json.dump(data, f)

    evaluator = GoldenSetEvaluator(golden_set_path=bad_path)
    safety_rate, diagnostics = evaluator.evaluate_crop_safety()
    assert safety_rate < 100.0
    assert len(diagnostics) > 0
