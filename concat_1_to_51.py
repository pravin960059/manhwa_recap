import os
import time
import subprocess

project_dir = "workspace/projects/Infinite Mage"
output_path = os.path.join(project_dir, "Chapters_1_to_51_Full.mp4").replace("\\", "/")

print("Waiting for all 51 chapters to finish...")
while True:
    all_exist = True
    video_files_ordered = []
    for c in range(1, 52):
        vp = os.path.join(project_dir, f"chapter_{c}", "final_video.mp4")
        if not os.path.exists(vp):
            all_exist = False
            break
        video_files_ordered.append(vp)
        
    if all_exist:
        print("All 51 chapters found! Concatenating...")
        break
    time.sleep(30)

concat_list = os.path.join(project_dir, "_concat_list_1_to_51.txt")
with open(concat_list, "w", encoding="utf-8") as f:
    for vf in video_files_ordered:
        abs_path = os.path.abspath(vf).replace("\\", "/")
        f.write(f"file '{abs_path}'\n")

ffmpeg_cmd = [
    "ffmpeg", "-y",
    "-f", "concat",
    "-safe", "0",
    "-i", concat_list,
    "-c", "copy",
    output_path
]

print("Running FFmpeg stream copy...")
subprocess.run(ffmpeg_cmd)

try:
    os.remove(concat_list)
except:
    pass

print(f"DONE! Saved to {output_path}")
