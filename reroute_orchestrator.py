import os
import sys
import time
import subprocess
import psutil

print("Starting Watchdog for Chapter 14...")

# Wait until Chapter 14 final_video.mp4 is created
target_file = os.path.join("workspace", "projects", "Infinite Mage", "chapter_14", "final_video.mp4")
while not os.path.exists(target_file):
    time.sleep(60)

print(f"\nChapter 14 completed! File found: {target_file}")
print("Killing batch_processor.py to prevent Chapter 15 from starting...")

# Kill batch processor
killed = False
for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
    try:
        cmdline = proc.info.get('cmdline', [])
        if cmdline and 'batch_processor.py' in ' '.join(cmdline):
            print(f"Found batch_processor.py (PID {proc.info['pid']}). Killing it...")
            proc.kill()
            killed = True
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        pass

if not killed:
    print("Could not find batch_processor.py running. It may have already exited.")

# Retry missing chapters with GPU
missing_chapters = [3, 4, 5, 7]
project_name = "Infinite Mage"
base_url = "https://asurascans.com/comics/infinite-mage-19cdf401/chapter/{}"

env = os.environ.copy()
env["PYTHONPATH"] = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
env["PYTHONUNBUFFERED"] = "1"

for ch in missing_chapters:
    print(f"\n{'='*50}\nRetrying Missing Chapter {ch} with GPU\n{'='*50}\n")
    url = base_url.format(ch)
    cmd = [
        sys.executable,
        "-u",
        os.path.join("agents", "orchestrator.py"),
        "--url", url,
        "--project", project_name,
        "--chapter", str(ch)
    ]
    try:
        subprocess.run(cmd, env=env, check=True)
    except subprocess.CalledProcessError as e:
        print(f"WARNING: Retrying chapter {ch} failed with code {e.returncode}")

# Stitch 1 through 14
print("\nStitching final movie for Chapters 1 to 14...")
project_dir = os.path.join("workspace", "projects", project_name)
successful_videos = []
for i in range(1, 15):
    vid = os.path.join(project_dir, f"chapter_{i}", "final_video.mp4")
    if os.path.exists(vid):
        successful_videos.append(vid)

if not successful_videos:
    print("No videos found to stitch.")
    sys.exit(1)

inputs_path = os.path.join(project_dir, "concat_1_to_14.txt")
with open(inputs_path, "w", encoding="utf-8") as f:
    for video_path in successful_videos:
        abs_path = os.path.abspath(video_path).replace('\\', '/')
        f.write(f"file '{abs_path}'\n")

final_movie_path = os.path.join(project_dir, "Infinite_Mage_Chapters_1_to_14_Full_Movie.mp4")
ffmpeg_cmd = [
    "ffmpeg", "-y", "-f", "concat", "-safe", "0",
    "-i", inputs_path,
    "-c", "copy",
    final_movie_path
]

try:
    subprocess.run(ffmpeg_cmd, check=True)
    print(f"\nSUCCESS! Stitched movie created at: {final_movie_path}")
except subprocess.CalledProcessError as e:
    print(f"\nERROR: Failed to stitch videos. FFmpeg returned code {e.returncode}")
