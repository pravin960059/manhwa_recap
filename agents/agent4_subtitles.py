"""
AGENT 4: Subtitle Generator - v2
- Generates Advanced SubStation Alpha (.ass) format subtitles
- Writes .ass format directly (no library dependency for building)
- Adds style and color based on `emotion_tag`
"""
import os
import json
from pydub import AudioSegment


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

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def ms_to_ass_time(ms: float) -> str:
    """Convert milliseconds to ASS time format: H:MM:SS.cc"""
    total_seconds = ms / 1000.0
    hours = int(total_seconds // 3600)
    minutes = int((total_seconds % 3600) // 60)
    seconds = total_seconds % 60
    centiseconds = int((seconds % 1) * 100)
    seconds = int(seconds)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"


def get_style_for_emotion(emotion: str) -> str:
    if emotion in ["INTENSE", "EXCITED", "SINISTER"]:
        return "Intense"
    elif emotion in ["WHISPER", "SORROWFUL"]:
        return "Whisper"
    elif emotion in ["DRAMATIC_PAUSE"]:
        return "Dramatic"
    return "Default"


def generate_subtitles(script_json: str, audio_dir: str, output_ass: str):
    os.makedirs(os.path.dirname(output_ass), exist_ok=True)

    with open(script_json, "r", encoding="utf-8") as f:
        data = json.load(f)
    script = data.get("script", [])

    lines = []
    current_time_ms = 0.0

    for i, panel in enumerate(script):
        if panel.get("skip"):
            continue

        text = panel.get("narration", "").strip()
        if not text:
            continue

        emotion = panel.get("emotion_tag", "CALM")
        style_name = get_style_for_emotion(emotion)

        # Get audio duration
        audio_file = os.path.join(audio_dir, f"audio_{i:04d}.wav")
        duration_ms = 2000  # Default fallback
        if os.path.exists(audio_file):
            try:
                audio = AudioSegment.from_file(audio_file)
                duration_ms = len(audio)
            except Exception:
                pass

        start_time = ms_to_ass_time(current_time_ms)
        end_time = ms_to_ass_time(current_time_ms + duration_ms)

        # Escape special .ass characters
        safe_text = text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
        # Replace newlines with \N for .ass format
        safe_text = safe_text.replace("\n", "\\N")

        line = f"Dialogue: 0,{start_time},{end_time},{style_name},,0,0,0,,{safe_text}"
        lines.append(line)

        current_time_ms += duration_ms

    with open(output_ass, "w", encoding="utf-8-sig") as f:
        f.write(ASS_HEADER)
        f.write("\n".join(lines))
        f.write("\n")

    print(f"[AGENT 4] Generated {len(lines)} styled subtitle events -> {output_ass}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--audio-dir", required=True)
    parser.add_argument("--out-ass", required=True)
    args = parser.parse_args()
    generate_subtitles(args.script, args.audio_dir, args.out_ass)
