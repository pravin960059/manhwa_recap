import numpy as np
from agents.strip_coverage import is_blank_or_margin_panel
from agents.script_verifier import sanitize_and_verify_chapter
from youtube_uploader import validate_upload_metadata


def test_blank_grey_panel_rejected():
    grey = np.full((600, 800, 3), 128, dtype=np.uint8)
    assert is_blank_or_margin_panel(grey) is True


def test_detailed_dark_panel_kept():
    rng = np.random.default_rng(42)
    panel = rng.integers(0, 255, size=(600, 800, 3), dtype=np.uint8)
    assert is_blank_or_margin_panel(panel) is False


def test_verifier_normalizes_aliases_and_catches_gender_mismatch():
    state = {
        "protagonist": {"canonical_name": "Aster", "gender": "male", "aliases_to_normalize": ["Asha", "Astor", "YL Aster"]},
        "characters": [
            {"name": "Alfin", "gender": "female", "aliases": []},
            {"name": "Duke Roderick", "gender": "male", "aliases": ["Borderick"]},
        ],
    }
    beats = [
        {"panel_idx": 0, "narration": "Right where we left off, YL Aster confronted Borderick, uwoooo!"},
        {"panel_idx": 1, "narration": "His father, Alfin, arrived to stop the fight."},
    ]
    report = sanitize_and_verify_chapter(beats, state, chapter_num=2, total_chapters=20, is_compilation=True)
    assert "Aster confronted Duke Roderick" in report.cleaned_beats[0]["narration"]
    assert "Right where we left off" not in report.cleaned_beats[0]["narration"]
    assert "uwoooo" not in report.cleaned_beats[0]["narration"]
    assert report.passed is False
    assert any("Alfin" in err for err in report.hard_errors)


def test_invalid_playlist_id_blocked_and_valid_accepted():
    bad_errs = validate_upload_metadata(
        title="Mocked as Wingless, He Regresses With 7 Wings [1-20]",
        description="Full recap #Manhwa #ManhwaRecap #RevengeManhwa",
        tags=["manhwa recap", "manhwa star"],
        playlist_id="BAD_PLAYLIST",
        chapters=[("0:00", "Cold Open")] * 6,
    )
    assert any("Invalid playlist ID" in e for e in bad_errs)

    ok_errs = validate_upload_metadata(
        title="Mocked as Wingless, He Regresses With 7 Wings [1-20]",
        description="Full recap #Manhwa #ManhwaRecap #RevengeManhwa",
        tags=["manhwa recap", "manhwa star"],
        playlist_id="PLXwCSZmV2tKc",
        chapters=[("0:00", "Cold Open")] * 6,
    )
    assert ok_errs == []
