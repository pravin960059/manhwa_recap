"""
Unit tests for Phase 6 Camera & Render Engine.
Verifies Section 9 of Technical Plan:
- Virtual camera rendering with sub-pixel affine warp (0 zoompan jitter).
- Automatic smoothness verification test.
- SQLite render_clips caching.
- FFmpeg concat demuxer chapter video assembly.
- Compiler integration with virtual camera.
"""

import os
import shutil
import tempfile
import pytest
import numpy as np
import cv2
import soundfile as sf

from agents.unified_database import init_registry, get_db_connection
from agents.render_engine import RenderEngine
from agents.virtual_camera import render_shot_clip, check_camera_smoothness
from agents.agent5_compiler import _render_clip


@pytest.fixture
def render_env():
    temp_dir = tempfile.mkdtemp()
    db_path = os.path.join(temp_dir, "test_render.db")
    clips_dir = os.path.join(temp_dir, "clips")
    init_registry(db_path=db_path)

    # Create dummy chapter & shots
    conn = get_db_connection(db_path)
    conn.execute("INSERT INTO chapters (id, series, number, source_hash) VALUES ('ch_render', 'series_test', 1, 'hash_src')")
    conn.execute("INSERT INTO shots (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h) VALUES ('shot_r1', 'ch_render', 0, 0, 0, 400, 600)")
    conn.execute("INSERT INTO shots (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h) VALUES ('shot_r2', 'ch_render', 1, 0, 0, 400, 600)")
    conn.commit()
    conn.close()

    # Create synthetic test panel image (400x600)
    img_path = os.path.join(temp_dir, "test_panel.png")
    test_img = np.zeros((600, 400, 3), dtype=np.uint8)
    cv2.rectangle(test_img, (50, 50), (350, 550), (100, 200, 100), -1)
    cv2.putText(test_img, "Shot Test", (80, 300), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 2)
    cv2.imwrite(img_path, test_img)

    # Create synthetic test audio (1.0s sine wave)
    audio_path = os.path.join(temp_dir, "test_audio.wav")
    sr = 24000
    t = np.linspace(0, 1.0, sr, endpoint=False)
    sine = (0.3 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
    sf.write(audio_path, sine, sr)

    yield {
        "dir": temp_dir,
        "db": db_path,
        "clips": clips_dir,
        "img": img_path,
        "audio": audio_path
    }
    shutil.rmtree(temp_dir, ignore_errors=True)


def test_virtual_camera_smoothness_gate():
    # Trajectory with smooth progression
    smooth_traj = [(float(i * 2), float(i * 3), 400.0, 600.0) for i in range(30)]
    is_smooth, peak_pos, peak_scale = check_camera_smoothness(smooth_traj, fps=30.0)
    assert is_smooth is True
    assert peak_scale <= 2.0


def test_render_engine_single_shot_and_cache(render_env):
    db_path = render_env["db"]
    clips_dir = render_env["clips"]
    img_path = render_env["img"]
    audio_path = render_env["audio"]

    engine = RenderEngine(
        db_path=db_path,
        clips_dir=clips_dir,
        out_w=640,
        out_h=360,
        fps=24
    )

    # First render: creates clip
    res1 = engine.render_single_shot(
        shot_id="shot_r1",
        image_path=img_path,
        audio_path=audio_path,
        duration_s=1.0,
        profile="standard"
    )
    assert os.path.exists(res1["path"])
    assert os.path.getsize(res1["path"]) > 1000
    assert res1["cached"] is False
    assert res1["qa"]["is_smooth"] is True

    # Second render: SQLite cache hit
    res2 = engine.render_single_shot(
        shot_id="shot_r1",
        image_path=img_path,
        audio_path=audio_path,
        duration_s=1.0,
        profile="standard"
    )
    assert res2["cached"] is True
    assert res2["path"] == res1["path"]


def test_render_engine_video_assembly(render_env):
    db_path = render_env["db"]
    clips_dir = render_env["clips"]
    img_path = render_env["img"]
    audio_path = render_env["audio"]
    temp_dir = render_env["dir"]

    engine = RenderEngine(
        db_path=db_path,
        clips_dir=clips_dir,
        out_w=640,
        out_h=360,
        fps=24
    )

    res1 = engine.render_single_shot(
        shot_id="shot_r1",
        image_path=img_path,
        audio_path=audio_path,
        duration_s=1.0,
        profile="standard"
    )
    res2 = engine.render_single_shot(
        shot_id="shot_r2",
        image_path=img_path,
        audio_path=audio_path,
        duration_s=1.0,
        profile="standard"
    )

    final_mp4 = os.path.join(temp_dir, "final_chapter.mp4")
    out_video = engine.assemble_chapter_video(
        clip_paths=[res1["path"], res2["path"]],
        output_mp4=final_mp4
    )
    assert os.path.exists(out_video)
    assert os.path.getsize(out_video) > 2000


def test_compiler_virtual_camera_integration(render_env):
    temp_dir = render_env["dir"]
    img_path = render_env["img"]
    audio_path = render_env["audio"]
    out_path = os.path.join(temp_dir, "compiler_clip.mp4")

    ok = _render_clip(
        ffmpeg="ffmpeg",
        panel_path=img_path,
        audio_paths=[audio_path],
        group_duration=1.0,
        fps=24,
        width=640,
        height=360,
        focal=(0.5, 0.5),
        zoom_in=True,
        zoom_end=1.1,
        out_path=out_path
    )
    assert ok is True
    assert os.path.exists(out_path)
    assert os.path.getsize(out_path) > 1000
