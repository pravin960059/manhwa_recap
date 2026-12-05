"""Render a vertical 9:16 YouTube Short from RE:START Chapter 1 (0:00-0:50)."""
import os
import subprocess

os.makedirs("workspace/shorts", exist_ok=True)
FONT = "C\\:/Windows/Fonts/arialbd.ttf"

SRC = r"D:\manhwa_recap_work\restart_regressed_player_21ch_16x9\chapter_1\chapter_1_story_16x9.mp4"
DST = r"workspace/shorts/short_restart_murdered.mp4"

# Blurred vertical backdrop + full 16:9 frame width-fit centered (keeps burned captions visible)
BASE_VF = (
    "split=2[bg][fg];"
    "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=25:2,eq=brightness=-0.15[bg2];"
    "[fg]scale=1080:-2[fg2];"
    "[bg2][fg2]overlay=0:(H-h)/2"
)

VF = (
    f"{BASE_VF},"
    f"drawtext=fontfile='{FONT}':text='MURDERED IN REAL LIFE':"
    f"fontcolor=yellow:fontsize=58:borderw=4:bordercolor=black:x=(w-text_w)/2:y=190,"
    f"drawtext=fontfile='{FONT}':text='WOKE UP 5Y EARLIER':"
    f"fontcolor=white:fontsize=58:borderw=4:bordercolor=black:x=(w-text_w)/2:y=280"
)

cmd = [
    "ffmpeg", "-y", "-ss", "0", "-t", "50", "-i", SRC,
    "-vf", VF, "-c:v", "libx264", "-preset", "fast", "-crf", "22",
    "-c:a", "aac", "-b:a", "128k", DST,
]
print("Rendering:", DST)
subprocess.run(cmd, check=True)
print("Done:", DST, round(os.path.getsize(DST) / (1024 * 1024), 2), "MB")
