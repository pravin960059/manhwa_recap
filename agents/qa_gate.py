"""Automated Pre-Upload QA Gate for Manhwa Star rendered videos, SRTs, thumbnails, and metadata."""
import json
import re
import subprocess
from pathlib import Path
from typing import List, Tuple

import cv2
import numpy as np

from youtube_uploader import validate_upload_metadata

BANNED_SRT_PATTERNS = [
    re.compile(r"Right where we left off", re.IGNORECASE),
    re.compile(r"\b(?:uwo+o+|gya+a+)\b", re.IGNORECASE),
    re.compile(r"-(?:sama|chan|kun)\b", re.IGNORECASE),
    re.compile(r"Onee-(?:chan|sama)", re.IGNORECASE),
    re.compile(r"the malone|Pelled by|I myself needs", re.IGNORECASE),
]


def probe_media(video_path: str) -> dict:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", video_path],
        text=True,
    )
    return json.loads(out)


def detect_long_silences(video_path: str, max_silence_s: float = 1.8) -> List[str]:
    proc = subprocess.run(
        ["ffmpeg", "-i", video_path, "-af", f"silencedetect=noise=-45dB:d={max_silence_s}", "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    hits = re.findall(r"silence_start:\s*([\d.]+).*?silence_duration:\s*([\d.]+)", proc.stderr, re.S)
    return [f"Silence {dur}s at t={start}s" for start, dur in hits]


def detect_intro_dead_frames(video_path: str, check_until_s: float = 30.0) -> List[str]:
    """Catch grey/blank screens in the critical first 30 seconds."""
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    errors = []
    t = 0.5
    while t <= check_until_s:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * fps))
        ok, frame = cap.read()
        if not ok:
            break
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if float(np.std(gray)) < 12.0 and float(cv2.Laplacian(gray, cv2.CV_64F).var()) < 15.0:
            errors.append(f"Dead/blank frame detected at t={t:.1f}s")
        t += 0.5
    cap.release()
    return errors


def check_srt_quality(srt_path: str, video_duration_s: float) -> List[str]:
    errors = []
    text = Path(srt_path).read_text(encoding="utf-8")
    if not text.strip().startswith("1\n00:00:00,"):
        errors.append("SRT does not start at 00:00:00 (cold open cues missing or misaligned).")
    for pat in BANNED_SRT_PATTERNS:
        matches = pat.findall(text)
        if matches:
            errors.append(f"SRT contains banned pattern {pat.pattern!r}: {matches[:3]}")
    return errors


def run_qa_gate(
    video_path: str,
    srt_path: str,
    thumb_path: str,
    title: str,
    description: str,
    tags: List[str],
    playlist_id: str,
    chapters: List[Tuple[str, str]],
) -> None:
    errors = []
    info = probe_media(video_path)
    v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    a_stream = next(s for s in info["streams"] if s["codec_type"] == "audio")
    duration_s = float(info["format"]["duration"])

    if int(v_stream["width"]) != 1920 or int(v_stream["height"]) != 1080:
        errors.append(f"Video resolution {v_stream['width']}x{v_stream['height']} != 1920x1080.")
    if int(a_stream["sample_rate"]) < 48000 or int(a_stream["channels"]) < 2:
        errors.append(f"Audio stream is {a_stream['sample_rate']}Hz/{a_stream['channels']}ch (expected 48000Hz stereo).")

    thumb = Path(thumb_path)
    if not thumb.exists() or thumb.stat().st_size > 2 * 1024 * 1024:
        errors.append("Thumbnail missing or exceeds 2 MB.")
    else:
        im = cv2.imread(str(thumb))
        if im is None or im.shape[:2] != (720, 1280):
            errors.append("Thumbnail dimensions are not 1280x720.")

    errors.extend(detect_intro_dead_frames(video_path))
    errors.extend(detect_long_silences(video_path))
    errors.extend(check_srt_quality(srt_path, duration_s))
    errors.extend(validate_upload_metadata(title, description, tags, playlist_id, chapters))

    if errors:
        report = "\n".join(f"  - {e}" for e in errors)
        raise SystemExit(f"QA GATE FAILED ({len(errors)} issues):\n{report}")

    print(f"QA GATE PASSED: {video_path} ({duration_s/60:.1f} min, 48kHz stereo, metadata valid).")
