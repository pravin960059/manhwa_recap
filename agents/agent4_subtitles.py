"""AGENT 4: Whisper Subtitle Generator
Transcribes narration.mp3 -> subtitles.srt (frame-accurate timestamps)
Uses faster-whisper (local, no API cost)
"""
import json
import os
import sys

from agents.cuda_path_setup import inject_cuda_dlls
inject_cuda_dlls()

from agents.common import get_workspace_dir  # noqa: E402


def format_timestamp(seconds):
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def get_word_timing_path(audio_file):
    base, _ = os.path.splitext(audio_file)
    return f"{base}.words.json"


def build_srt_from_word_timings(word_timings):
    segments = []
    current_words = []
    current_start = None
    current_end = None

    for word in word_timings:
        text = word.get("text", "").strip()
        if not text:
            continue
        start = float(word.get("offset", 0.0))
        end = start + float(word.get("duration", 0.0))
        if current_start is None:
            current_start = start
        current_words.append(text)
        current_end = end

        joined = " ".join(current_words)
        should_flush = (
            len(current_words) >= 8
            or (current_end - current_start) >= 4.0
            or text.endswith((".", "!", "?", ",", ";", ":"))
        )
        if should_flush:
            segments.append((current_start, current_end, joined))
            current_words = []
            current_start = None
            current_end = None

    if current_words and current_start is not None and current_end is not None:
        segments.append((current_start, current_end, " ".join(current_words)))

    srt_lines = []
    for i, (start, end, text) in enumerate(segments, start=1):
        srt_lines.append(f"{i}\n{format_timestamp(start)} --> {format_timestamp(end)}\n{text}\n")
    return "\n".join(srt_lines)


def run(audio_file=None, output_file=None):
    from faster_whisper import WhisperModel
    print("[AGENT 4] Generating subtitles with Whisper...")
    workspace_dir = get_workspace_dir()
    if not audio_file:
        audio_file = os.path.join(workspace_dir, "narration.mp3")
    if not output_file:
        output_file = os.path.join(workspace_dir, "subtitles.srt")
    if os.path.exists(output_file) and os.path.getsize(output_file) > 10:
        print(f"[AGENT 4] Subtitles already generated at {output_file}. Skipping.")
        return output_file

    out_dir = os.path.dirname(output_file)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    word_timing_path = get_word_timing_path(audio_file)
    if os.path.exists(word_timing_path) and os.path.getsize(word_timing_path) > 10:
        print("[AGENT 4] Found Edge-TTS word timings. Building subtitles without Whisper...")
        with open(word_timing_path, "r", encoding="utf-8") as f:
            word_timings = json.load(f)
        subtitle_text = build_srt_from_word_timings(word_timings)
        with open(output_file, "w", encoding="utf-8") as f:
            f.write(subtitle_text)
        print(f"[AGENT 4] Subtitles saved from word timings -> {output_file}")
        return output_file

    print("[AGENT 4] Initializing WhisperModel on CUDA...")
    try:
        model = WhisperModel("small", device="cuda", compute_type="float16")
    except Exception as e:
        print(f"[AGENT 4] GPU initialization failed ({e}). Running on CPU...")
        model = WhisperModel("small", device="cpu", compute_type="int8")

    segments, info = model.transcribe(audio_file, beam_size=5, vad_filter=True, chunk_length=30)
    srt_lines = []
    for i, segment in enumerate(segments, start=1):
        start = format_timestamp(segment.start)
        end = format_timestamp(segment.end)
        text = segment.text.strip()
        srt_lines.append(f"{i}\n{start} --> {end}\n{text}\n")

    with open(output_file, "w", encoding="utf-8") as f:
        f.write("\n".join(srt_lines))
    print(f"[AGENT 4] Subtitles saved -> {output_file}")
    return output_file


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Generate subtitles")
    parser.add_argument("--audio", default=None, help="Audio path")
    parser.add_argument("--output", default=None, help="Output subtitles path")
    args = parser.parse_args()
    run(audio_file=args.audio, output_file=args.output)
