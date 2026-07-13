import os
import json
import re
from pydub import AudioSegment
from agents.common import get_logger

log = get_logger("agent4")

ASS_HEADER = """[Script Info]
Title: Manhwa Recap Subtitles
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,24,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,2,10,10,20,1
Style: Intense,Impact,28,&H003232FF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,10,10,25,1
Style: Whisper,Arial,20,&H00C8C8C8,&H000000FF,&H00000000,&H80000000,0,-1,0,0,100,100,0,0,1,1,1,2,10,10,20,1
Style: Dramatic,Georgia,26,&H0000D7FF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,2,10,10,22,1
Style: TopBanner,Arial,22,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,8,40,40,800,1
Style: BottomBanner,Arial,22,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,2,40,40,80,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

# Keywords that suggest content is in upper/middle/lower portion of panel
UPPER_CONTENT_KEYWORDS = ["face", "head", "eyes", "hair", "expression", "look", "stare", "glare", "smile", "frown", "speech", "bubble", "dialogue", "think", "thought"]
MIDDLE_CONTENT_KEYWORDS = ["body", "chest", "arm", "hand", "weapon", "sword", "fist", "punch", "kick", "action", "fight", "clash", "impact", "slash", "stab", "block", "dodge"]
LOWER_CONTENT_KEYWORDS = ["leg", "foot", "ground", "floor", "feet", "standing", "kneel", "fall", "land", "step", "walk", "run", "shadow", "blood", "pool"]


def ms_to_ass_time(ms):
    total_seconds = ms / 1000.0
    hours = int(total_seconds // 3600)
    minutes = int((total_seconds % 3600) // 60)
    seconds = total_seconds % 60
    centiseconds = int((seconds % 1) * 100)
    seconds = int(seconds)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"


def get_style_for_emotion(emotion):
    if emotion in ["INTENSE", "EXCITED", "SINISTER"]:
        return "Intense"
    elif emotion in ["WHISPER", "SORROWFUL"]:
        return "Whisper"
    elif emotion in ["DRAMATIC_PAUSE"]:
        return "Dramatic"
    return "Default"


def detect_subtitle_position(text, visual_desc=""):
    """
    Detect optimal subtitle vertical position based on text content and visual description.
    Returns (style_suffix, margin_v) where style_suffix is added to base style name
    and margin_v is the vertical margin from bottom (for Alignment 2) or top (for Alignment 8).
    """
    combined = (text + " " + visual_desc).lower()
    
    upper_score = sum(1 for kw in UPPER_CONTENT_KEYWORDS if kw in combined)
    middle_score = sum(1 for kw in MIDDLE_CONTENT_KEYWORDS if kw in combined)
    lower_score = sum(1 for kw in LOWER_CONTENT_KEYWORDS if kw in combined)
    
    # Default: bottom (Alignment 2, MarginV from bottom)
    if upper_score > lower_score and upper_score > middle_score:
        # Content in upper area -> place subtitle at bottom (default)
        return "", 20
    elif lower_score > upper_score and lower_score > middle_score:
        # Content in lower area -> place subtitle at top (Alignment 8)
        return "Top", 80
    else:
        # Middle content -> use bottom banner style with higher margin
        return "Bottom", 120


def wrap_text(text, max_chars_per_line=42, max_lines=2):
    """Wrap text to fit within max_chars_per_line and max_lines."""
    words = text.split()
    lines = []
    current_line = []
    current_length = 0
    
    for word in words:
        if current_length + len(word) + 1 <= max_chars_per_line:
            current_line.append(word)
            current_length += len(word) + 1
        else:
            if current_line:
                lines.append(" ".join(current_line))
            current_line = [word]
            current_length = len(word)
            if len(lines) >= max_lines - 1:
                break
    
    if current_line:
        lines.append(" ".join(current_line))
    
    # If still too many lines, truncate
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:max_chars_per_line-3] + "..."
    
    return "\\N".join(lines)


def generate_subtitles(script_json, audio_dir, output_ass):
    os.makedirs(os.path.dirname(output_ass), exist_ok=True)

    with open(script_json, "r", encoding="utf-8") as f:
        data = json.load(f)
    script = data.get("script", [])

    non_skipped = [p for p in script if not p.get("skip") and p.get("narration", "").strip()]
    if not non_skipped:
        log.warning("No non-skipped panels with narration found")
        with open(output_ass, "w", encoding="utf-8-sig") as f:
            f.write(ASS_HEADER)
        return

    total_words = sum(len(p["narration"].split()) for p in non_skipped)
    total_audio_duration_ms = 0.0

    for panel in non_skipped:
        idx = script.index(panel)
        audio_file = os.path.join(audio_dir, f"audio_{idx:04d}.wav")
        if os.path.exists(audio_file):
            try:
                audio = AudioSegment.from_file(audio_file)
                total_audio_duration_ms += len(audio) + 300
            except Exception:
                total_audio_duration_ms += len(panel["narration"]) * 60 + 300
        else:
            total_audio_duration_ms += len(panel["narration"]) * 60 + 300

    total_audio_duration_ms = max(total_audio_duration_ms, 1000)

    lines = []
    current_time_ms = 0.0

    for panel in non_skipped:
        idx = script.index(panel)
        text = panel["narration"].strip()
        word_count = len(text.split())
        emotion = panel.get("emotion_tag", "CALM")
        
        # Detect subtitle position based on panel content
        visual_desc = panel.get("visual_description", "") if isinstance(panel, dict) else ""
        characters = panel.get("characters_visible", []) if isinstance(panel, dict) else []
        position_context = visual_desc + " " + " ".join(characters)
        
        position_suffix, margin_v = detect_subtitle_position(text, position_context)
        base_style = get_style_for_emotion(emotion)
        style_name = base_style + position_suffix
        
        audio_file = os.path.join(audio_dir, f"audio_{idx:04d}.wav")
        panel_duration_ms = (word_count / total_words) * total_audio_duration_ms if total_words > 0 else 2000

        if os.path.exists(audio_file):
            try:
                audio = AudioSegment.from_file(audio_file)
                panel_duration_ms = len(audio) + 300
            except Exception:
                pass

        start_time = ms_to_ass_time(current_time_ms)
        end_time = ms_to_ass_time(current_time_ms + panel_duration_ms)

        # Wrap long text
        safe_text = text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
        safe_text = wrap_text(safe_text.replace("\n", " "))

        # Add marginV override for positioning
        margin_override = f",,,{margin_v}"
        
        line = f"Dialogue: 0,{start_time},{end_time},{style_name},,0,0{margin_override},,{safe_text}"
        lines.append(line)
        current_time_ms += panel_duration_ms

    with open(output_ass, "w", encoding="utf-8-sig") as f:
        f.write(ASS_HEADER)
        f.write("\n".join(lines))
        f.write("\n")

    log.info(f"Generated {len(lines)} styled subtitle events -> {output_ass}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--audio-dir", required=True)
    parser.add_argument("--out-ass", required=True)
    args = parser.parse_args()
    generate_subtitles(args.script, args.audio_dir, args.out_ass)