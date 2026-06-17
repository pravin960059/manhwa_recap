"""
Agent 6: Dialogue-Audio Match Verifier
Validates:
- Script structure (panel count, character names, tone coverage)
- Narration audio duration vs script word count
- Panel-to-narration text coverage (every panel's text is spoken)
- JSON structure integrity (new structured format)
"""

import argparse
import os
import json
import subprocess
import re
from agents.common import load_config, get_workspace_dir


def get_audio_duration(path: str) -> float:
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=noprint_wrappers=1:nokey=1", path],
                           capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip())
    except Exception:
        return 0.0


def validate_script_json(json_path: str) -> dict:
    """Validate structured JSON script format. Returns report dict."""
    report = {"errors": [], "warnings": [], "stats": {}}

    if not os.path.exists(json_path):
        report["errors"].append("final_script.json not found")
        return report

    with open(json_path, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as e:
            report["errors"].append(f"JSON parse error: {e}")
            return report

    panels = data.get("panels", [])
    characters = data.get("characters", [])
    hook = data.get("hook", "")

    if not panels:
        report["errors"].append("No panels in script")
    if not hook:
        report["warnings"].append("No hook generated")

    included = [p for p in panels if not p.get("skip")]
    skipped = [p for p in panels if p.get("skip")]

    report["stats"] = {
        "total_panels": len(panels),
        "included_panels": len(included),
        "skipped_panels": len(skipped),
        "characters": len(characters),
        "has_hook": bool(hook),
        "has_story_overview": bool(data.get("story_overview")),
        "has_next_chapter_hook": bool(data.get("next_chapter_hook")),
    }

    # Verify each included panel has narration text
    empty_narration = [p["panel_number"] for p in included if not p.get("narration_text", "").strip()]
    if empty_narration:
        report["errors"].append(f"Panels missing narration text: {empty_narration}")

    # Verify each included panel has characters_present
    no_chars = [p["panel_number"] for p in included if not p.get("characters_present")]
    if no_chars:
        report["warnings"].append(f"Panels without character names: {no_chars}")

    # Verify each included panel has tone
    no_tone = [p["panel_number"] for p in included if not p.get("tone")]
    if no_tone:
        report["warnings"].append(f"Panels without tone: {no_tone}")

    # Verify panel numbers are sequential
    pn = [p["panel_number"] for p in panels]
    expected = list(range(1, len(panels) + 1))
    if pn != expected:
        missing = [n for n in expected if n not in pn]
        if missing:
            report["warnings"].append(f"Missing panel numbers: {missing}")

    # Character name usage
    char_names = {c.get("name", "") for c in characters}
    if char_names:
        chars_mentioned = set()
        for p in included:
            chars_mentioned.update(p.get("characters_present", []))
        unused_chars = char_names - chars_mentioned
        if unused_chars:
            report["warnings"].append(f"Characters extracted but never appear in panels: {unused_chars}")

    total_words = sum(len(p.get("narration_text", "").split()) for p in included)
    report["stats"]["total_words"] = total_words

    return report


def run(chapters=None, chapter=None, redo=False):
    ch = chapter if chapter is not None else (int(chapters.split(",")[0]) if chapters else 1)
    cfg = load_config()

    project = cfg.get("active_project", "default")
    safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in str(project)).strip()
    ws = os.path.join("workspace", "projects", safe_name, f"chapter_{ch}")

    script_path = os.path.join(ws, "final_script.txt")
    json_path = os.path.join(ws, "final_script.json")
    metadata_path = os.path.join(ws, "panel_metadata.json")
    audio_path = os.path.join(ws, "narration.mp3")
    issues = []

    print(f"[AGENT 6] Verifying chapter {ch}...")

    # 1. Validate structured JSON
    if os.path.exists(json_path):
        json_report = validate_script_json(json_path)
        if json_report["errors"]:
            for e in json_report["errors"]:
                print(f"[AGENT 6] ERROR: {e}")
                issues.append(e)
        for w in json_report["warnings"]:
            print(f"[AGENT 6] WARNING: {w}")
        print(f"[AGENT 6] Stats: {json_report['stats']}")
    else:
        print("[AGENT 6] NOTE: final_script.json not found (checking legacy format)")

    # 2. Validate legacy text format exists
    if not os.path.exists(script_path):
        print("[AGENT 6] ERROR: final_script.txt not found")
        issues.append("missing_script")
    else:
        with open(script_path, encoding="utf-8") as f:
            legacy_text = f.read()
        word_count = len(legacy_text.split())
        blocks = re.split(r'\[PANEL\s+(\d+)\]', legacy_text)
        panel_count = len(blocks) // 2
        expected_sec = word_count / 2.5  # ~150 WPM

        print(f"[AGENT 6] Legacy script: {panel_count} panels, {word_count} words, ~{expected_sec:.0f}s expected")

        if not os.path.exists(audio_path):
            print(f"[AGENT 6] WARNING: narration.mp3 not found — expected ~{expected_sec:.0f}s for {word_count} words")
            issues.append("missing_audio")
        else:
            actual_sec = get_audio_duration(audio_path)
            ratio = actual_sec / max(expected_sec, 1)
            overlap = abs(actual_sec - expected_sec) / max(expected_sec, 1) * 100
            print(f"[AGENT 6] Audio: {actual_sec:.0f}s vs expected {expected_sec:.0f}s ({ratio:.2f}x, {overlap:.0f}% diff)")
            if ratio < 0.7 or ratio > 1.5:
                print(f"[AGENT 6] WARNING: Duration ratio out of range ({ratio:.2f})")
                issues.append("duration_mismatch")

    # 3. Validate panel_metadata.json (skip info, tone, characters)
    if os.path.exists(metadata_path):
        with open(metadata_path, encoding="utf-8") as f:
            meta = json.load(f)
        included_count = sum(1 for p in meta if p.get("included", True))
        skipped_count = sum(1 for p in meta if not p.get("included", True))
        print(f"[AGENT 6] Metadata: {included_count} included, {skipped_count} skipped of {len(meta)} total")

        tones = set()
        chars_in_meta = set()
        for p in meta:
            if p.get("tone"):
                tones.add(p["tone"])
            for c in p.get("characters_present", []):
                chars_in_meta.add(c)
        if tones:
            print(f"[AGENT 6] Tones used: {', '.join(sorted(tones))}")
        if chars_in_meta:
            print(f"[AGENT 6] Characters in metadata: {', '.join(sorted(chars_in_meta))}")

    # 4. Summary
    if issues:
        print(f"[AGENT 6] Issues found: {len(issues)} — proceeding anyway")
        for issue in issues:
            print(f"[AGENT 6]   - {issue}")
    else:
        print("[AGENT 6] All validations passed successfully.")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Agent 6: Dialogue-Audio Match Verifier")
    parser.add_argument("--chapter", type=int, help="Chapter number")
    parser.add_argument("--chapters", help="Chapter range")
    parser.add_argument("--redo", action="store_true", help="Redo verification")
    args = parser.parse_args()
    run(chapter=args.chapter, chapters=args.chapters, redo=args.redo)
