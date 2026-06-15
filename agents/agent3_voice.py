"""
AGENT 3: Text-to-Speech Voice Generator
- Primary: NVIDIA NIM Parakeet-TTS (cloud, ~seconds, OpenAI-compatible)
- Fallback: Edge-TTS (free, ~10-15 min)
- Word-boundary alignment via faster-whisper tiny + GPU
- Outputs: workspace/narration.mp3 + workspace/narration.words.json
"""

import asyncio
import json
import os
import re
import sys
import time

from agents.common import load_config, get_workspace_dir, get_api_key


def get_word_timing_path(output_path):
    base, _ = os.path.splitext(output_path)
    return f"{base}.words.json"


def nim_tts_sync(text: str, output_path: str, config: dict) -> bool:
    """
    Synchronous NIM Parakeet-TTS via OpenAI-compatible /v1/audio/speech.
    Returns True on success, False on failure (caller falls back to edge-tts).
    """
    api_key = get_api_key(config)
    base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
    model = config.get("nim_tts_model", "nvidia/parakeet-tts-1.1b")
    voice = config.get("nim_tts_voice", "default")
    max_retries = config.get("nim_tts_retries", 2)

    try:
        from openai import OpenAI
    except ImportError:
        print("[AGENT 3] openai SDK not installed, cannot use NIM TTS")
        return False

    client = OpenAI(api_key=api_key, base_url=base_url)

    for attempt in range(max_retries):
        try:
            response = client.audio.speech.create(
                model=model,
                voice=voice,
                input=text,
                response_format="mp3",
            )
            response.stream_to_file(output_path)
            return True
        except Exception as e:
            print(f"[AGENT 3] NIM TTS attempt {attempt + 1}/{max_retries} failed: {e}")
            if attempt < max_retries - 1:
                time.sleep(2)
    return False


def word_align_with_whisper(audio_path: str, full_text: str) -> list[dict] | None:
    """
    Run faster-whisper tiny on the generated audio, return word timings.
    Returns None if alignment fails (caller degrades gracefully).
    """
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("[AGENT 3] faster-whisper not installed, skipping word alignment")
        return None

    try:
        model = WhisperModel("tiny", device="cuda", compute_type="float16")
        segments, _ = model.transcribe(audio_path, language="en", word_timestamps=True)

        whisper_words = []
        for seg in segments:
            for w in seg.words:
                if w.word:
                    whisper_words.append({
                        "text": w.word.strip(),
                        "offset": w.start,
                        "duration": w.end - w.start,
                    })

        if not whisper_words:
            return None

        expected_tokens = full_text.lower().split()
        matched = sum(1 for w in whisper_words if w["text"].lower().strip(".,!?;:'\"") in expected_tokens)
        match_ratio = matched / max(len(expected_tokens), 1)

        if match_ratio < 0.5:
            print(f"[AGENT 3] Whisper alignment match ratio too low ({match_ratio:.0%}), discarding")
            return None

        print(f"[AGENT 3] Whisper alignment: {len(whisper_words)} words ({match_ratio:.0%} match)")
        return whisper_words

    except Exception as e:
        print(f"[AGENT 3] Whisper alignment failed: {e}")
        return None


async def generate_voice_async(text, voice, output_path, word_timing_path):
    """Edge-TTS async generation (fallback path, preserved unchanged)."""
    import edge_tts
    communicate = edge_tts.Communicate(text, voice, boundary="WordBoundary")
    audio_chunks = bytearray()
    word_timings = []

    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio_chunks.extend(chunk["data"])
        elif chunk["type"] == "WordBoundary":
            word_timings.append({
                "text": chunk["text"],
                "offset": chunk["offset"] / 10_000_000,
                "duration": chunk["duration"] / 10_000_000,
            })

    with open(output_path, "wb") as f:
        f.write(audio_chunks)
    if word_timings:
        with open(word_timing_path, "w", encoding="utf-8") as f:
            json.dump(word_timings, f, ensure_ascii=False)


def run(script_file=None, output_file=None):
    print("[AGENT 3] Generating voice narration...")
    config = load_config()
    workspace_dir = get_workspace_dir()

    if not script_file:
        script_file = os.path.join(workspace_dir, "final_script.txt")
    if not output_file:
        output_file = os.path.join(workspace_dir, "narration.mp3")

    word_timing_path = get_word_timing_path(output_file)

    if os.path.exists(output_file) and os.path.getsize(output_file) > 1000:
        if os.path.exists(script_file) and os.path.getmtime(output_file) > os.path.getmtime(script_file):
            if os.path.exists(word_timing_path) and os.path.getsize(word_timing_path) > 10:
                print(f"[AGENT 3] Narration already generated (up-to-date). Skipping.")
                return output_file
            print("[AGENT 3] Audio is current but word timings are missing. Regenerating.")

    with open(script_file, "r", encoding="utf-8") as f:
        script_text = f.read()

    # Clean up sections, headers, and skip directives
    cleaned_lines = []
    for line in script_text.splitlines():
        line_stripped = line.strip()
        if not line_stripped:
            continue
        # Skip headers like [HOOK], [PANEL X], [NEXT CHAPTER], [STORY SO FAR]
        if line_stripped.startswith("[") and line_stripped.endswith("]"):
            continue
        # Skip instructions like (Skip: credit page) or (Skip: ad panel)
        if line_stripped.startswith("(") and line_stripped.endswith(")"):
            if "skip" in line_stripped.lower():
                continue
        cleaned_lines.append(line_stripped)

    cleaned_text = " ".join(cleaned_lines).strip()

    out_dir = os.path.dirname(output_file)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    tts_engine = config.get("tts_engine", "nim-tts")

    if tts_engine == "nim-tts":
        print("[AGENT 3] Using NIM Parakeet-TTS (GPU cloud)...")
        success = nim_tts_sync(cleaned_text, output_file, config)
        if success:
            print(f"[AGENT 3] NIM TTS audio generated -> {output_file}")
            word_timings = word_align_with_whisper(output_file, cleaned_text)
            if word_timings:
                with open(word_timing_path, "w", encoding="utf-8") as f:
                    json.dump(word_timings, f, ensure_ascii=False)
                print(f"[AGENT 3] Word timings (whisper-aligned) -> {word_timing_path}")
            else:
                print("[AGENT 3] Word timings unavailable; compiler will use proportional timing.")
            return output_file
        print("[AGENT 3] NIM TTS failed. Falling back to Edge-TTS...")

    print("[AGENT 3] Using Edge-TTS (local)...")
    voice = config.get("edge_tts_voice", "en-US-GuyNeural")
    asyncio.run(generate_voice_async(cleaned_text, voice, output_file, word_timing_path))
    print(f"[AGENT 3] Edge-TTS voice generated -> {output_file}")
    if os.path.exists(word_timing_path) and os.path.getsize(word_timing_path) > 10:
        print(f"[AGENT 3] Word timings (edge-tts) -> {word_timing_path}")
    return output_file


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Generate voice narration")
    parser.add_argument("--script", default=None)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    run(script_file=args.script, output_file=args.output)
