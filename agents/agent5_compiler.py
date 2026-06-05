"""
AGENT 5: FFmpeg Video Compiler
- Combines: panels + narration + subtitles + BGM
- Applies Ken Burns zoom effect to every panel
- Outputs: output/final_video.mp4 (YouTube ready)
"""

import subprocess
import os
import json
import glob
from pathlib import Path

def load_config():
    with open("config/settings.json") as f:
        return json.load(f)

def get_audio_duration(audio_path: str) -> float:
    """Get duration of audio file in seconds using ffprobe"""
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return float(result.stdout.strip())

def run(
    panels_dir: str = "workspace/panels",
    audio_file: str = "workspace/narration.mp3",
    subtitle_file: str = "workspace/subtitles.srt",
    bgm_file: str = "input/bg_music.mp3",
    output_file: str = "output/final_video.mp4"
):
    print("[AGENT 5] Compiling final video...")
    
    os.makedirs("output", exist_ok=True)
    config = load_config()
    
    # Get sorted list of panel images
    panels = sorted(glob.glob(os.path.join(panels_dir, "panel_*.png")))
    if not panels:
        raise FileNotFoundError(f"No panels found in {panels_dir}")
    
    total_panels = len(panels)
    audio_duration = get_audio_duration(audio_file)
    
    # Time each panel gets on screen
    panel_duration = audio_duration / total_panels
    zoom_rate = config.get("ken_burns_zoom_rate", 0.0003)
    bgm_vol = config.get("bgm_volume", 0.12)
    fps = config.get("output_fps", 30)
    
    print(f"[AGENT 5] {total_panels} panels | {audio_duration:.1f}s audio | {panel_duration:.2f}s per panel")
    
    # Build FFmpeg filter chain for Ken Burns effect on each panel
    # Each panel: slow zoom from 1.0x to 1.15x over its duration
    filter_parts = []
    for i, panel in enumerate(panels):
        zoom_end = 1.0 + zoom_rate * panel_duration * fps
        filter_parts.append(
            f"[{i}:v]scale=1920:1080:force_original_aspect_ratio=increase,"
            f"crop=1920:1080,"
            f"zoompan=z='min(zoom+{zoom_rate},1.15)':d={int(panel_duration * fps)}:fps={fps}:s=1920x1080,"
            f"setsar=1[v{i}]"
        )
    
    # Concatenate all panel clips
    concat_inputs = "".join([f"[v{i}]" for i in range(total_panels)])
    filter_parts.append(f"{concat_inputs}concat=n={total_panels}:v=1:a=0[vout]")
    
    filter_complex = "; ".join(filter_parts)
    
    # Build ffmpeg input args (one per panel)
    input_args = []
    for panel in panels:
        input_args += ["-loop", "1", "-t", str(panel_duration), "-i", panel]
    
    # Add audio inputs
    input_args += ["-i", audio_file]
    narration_idx = total_panels
    
    has_bgm = os.path.exists(bgm_file)
    if has_bgm:
        input_args += ["-i", bgm_file]
        bgm_idx = total_panels + 1
        audio_filter = (
            f"[{narration_idx}:a]volume=1.0[narr];"
            f"[{bgm_idx}:a]volume={bgm_vol},aloop=loop=-1:size=2e+09[bgm];"
            f"[narr][bgm]amix=inputs=2:duration=first[aout]"
        )
        filter_complex += "; " + audio_filter
        audio_map = "[aout]"
    else:
        audio_map = f"{narration_idx}:a"
    
    # Check if subtitle file exists
    subtitle_filter = ""
    if os.path.exists(subtitle_file):
        abs_sub = os.path.abspath(subtitle_file)
        # Use forward slashes and escape backslashes for FFmpeg on Windows
        abs_sub = abs_sub.replace('\\', '/')
        # On Windows, drive letters like C: need to be escaped as C\: for FFmpeg subtitle filter
        if ':' in abs_sub:
            abs_sub = abs_sub.replace(':', '\\:')
        subtitle_filter = f"[vout]subtitles='{abs_sub}':force_style='FontName=Arial,FontSize=18,PrimaryColour=&HFFFFFF,OutlineColour=&H000000,Outline=2,Shadow=1,Alignment=2'[vfinal]"
        filter_complex += "; " + subtitle_filter
        final_video_map = "[vfinal]"
    else:
        final_video_map = "[vout]"
    
    # Final FFmpeg command
    cmd = [
        "ffmpeg", "-y",
        *input_args,
        "-filter_complex", filter_complex,
        "-map", final_video_map,
        "-map", audio_map,
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "18",
        "-c:a", "aac",
        "-b:a", "192k",
        "-t", str(audio_duration),
        "-movflags", "+faststart",
        output_file
    ]
    
    print("[AGENT 5] Running FFmpeg — this will take a few minutes...")
    result = subprocess.run(cmd, capture_output=True, text=True)
    
    if result.returncode != 0:
        print("[AGENT 5] FFmpeg ERROR:")
        print(result.stderr[-3000:])  # last 3000 chars of error
        raise RuntimeError("FFmpeg failed")
    
    size_mb = os.path.getsize(output_file) / (1024 * 1024)
    print(f"[AGENT 5] ✅ Video compiled → {output_file} ({size_mb:.1f} MB)")
    return output_file

if __name__ == "__main__":
    run()
