"""Render a punchy 9:16 YouTube Short from Heavenly Demon Destroys the Tower Chapter 1 (0:00-0:48)."""
import os
import subprocess

os.makedirs(r"D:\manhwa_recap_work\heavenly_demon_tower_20ch_16x9\shorts", exist_ok=True)
FONT = "C\\:/Windows/Fonts/arialbd.ttf"

SRC = r"D:\manhwa_recap_work\heavenly_demon_tower_20ch_16x9\chapter_1\chapter_1_story_16x9.mp4"
DST = r"D:\manhwa_recap_work\heavenly_demon_tower_20ch_16x9\shorts\short_hdt_trash_rank.mp4"

BASE_VF = (
    "split=2[bg][fg];"
    "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=25:2,eq=brightness=-0.15[bg2];"
    "[fg]scale=1080:-2[fg2];"
    "[bg2][fg2]overlay=0:(H-h)/2"
)

VF = (
    f"{BASE_VF},"
    f"drawtext=fontfile='{FONT}':text='MOCKED HIS RANK?!':"
    f"fontcolor=yellow:fontsize=64:borderw=5:bordercolor=black:x=(w-text_w)/2:y=185,"
    f"drawtext=fontfile='{FONT}':text='HEAVENLY DEMON':"
    f"fontcolor=white:fontsize=64:borderw=5:bordercolor=black:x=(w-text_w)/2:y=275,"
    f"drawtext=fontfile='{FONT}':text='FULL RECAP IN RELATED VIDEO':"
    f"fontcolor=yellow:fontsize=40:borderw=4:bordercolor=black:x=(w-text_w)/2:y=1420"
)

cmd = [
    "ffmpeg", "-y", "-ss", "0", "-t", "48", "-i", SRC,
    "-vf", VF, "-c:v", "libx264", "-preset", "fast", "-crf", "22",
    "-c:a", "aac", "-b:a", "128k", DST,
]
print("Rendering:", DST)
subprocess.run(cmd, check=True)
print("Done:", DST, round(os.path.getsize(DST) / (1024 * 1024), 2), "MB")
