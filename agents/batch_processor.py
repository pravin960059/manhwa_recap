import argparse
import subprocess
import os
import sys

def main():
    parser = argparse.ArgumentParser(description="Batch Process Manhwa Chapters")
    parser.add_argument("--start", type=int, required=True, help="Start chapter number")
    parser.add_argument("--end", type=int, required=True, help="End chapter number")
    parser.add_argument("--project", type=str, required=True, help="Project Name")
    parser.add_argument("--base-url", type=str, required=True, help="Base URL format containing {chapter}")
    args = parser.parse_args()

    project_dir = os.path.join("workspace", "projects", args.project)
    os.makedirs(project_dir, exist_ok=True)
    
    successful_videos = []

    for chapter_num in range(args.start, args.end + 1):
        print(f"\n{'='*50}")
        print(f"BATCH PROCESSOR: Starting Chapter {chapter_num}")
        print(f"{'='*50}\n")
        
        # Build the exact URL for this chapter. Assumes {chapter} placeholder.
        # Example: "https://asurascans.com/comics/infinite-mage-19cdf401/chapter/{chapter}"
        url = args.base_url.replace("{chapter}", str(chapter_num))
        
        # Run the orchestrator
        # Set PYTHONPATH so the agent imports work correctly
        env = os.environ.copy()
        env["PYTHONPATH"] = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        
        cmd = [
            sys.executable,
            os.path.join("agents", "orchestrator.py"),
            "--url", url,
            "--project", args.project,
            "--chapter", str(chapter_num)
        ]
        
        try:
            # We don't want the batch script to die if one chapter fails, so we catch errors
            result = subprocess.run(cmd, env=env, check=True)
            
            # Check if the video was actually created
            final_video_path = os.path.join(project_dir, f"chapter_{chapter_num}", "final_video.mp4")
            if os.path.exists(final_video_path):
                successful_videos.append(final_video_path)
            else:
                print(f"[BATCH PROCESSOR] WARNING: Orchestrator succeeded but {final_video_path} not found.")
                
        except subprocess.CalledProcessError as e:
            print(f"[BATCH PROCESSOR] ERROR: Chapter {chapter_num} failed with code {e.returncode}. Skipping to next.")
            continue

    # Stitch the successful videos together
    if not successful_videos:
        print("[BATCH PROCESSOR] No successful videos to stitch.")
        return

    print("\n[BATCH PROCESSOR] All chapters processed. Stitching final movie...")
    
    # Create the inputs.txt file for FFmpeg concat demuxer
    inputs_path = os.path.join(project_dir, "concat_inputs.txt")
    with open(inputs_path, "w", encoding="utf-8") as f:
        for video_path in successful_videos:
            # Format: file 'path/to/video.mp4'
            # We use absolute paths and replace backslashes to avoid FFmpeg escaping issues on Windows
            abs_path = os.path.abspath(video_path).replace('\\', '/')
            f.write(f"file '{abs_path}'\n")
            
    final_movie_path = os.path.join(project_dir, f"{args.project}_Chapters_{args.start}_to_{args.end}_Full_Movie.mp4")
    
    # Run FFmpeg concat
    # -safe 0 is required when using absolute paths
    # -c copy ensures we don't re-encode, so it takes seconds instead of hours
    ffmpeg_cmd = [
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", inputs_path,
        "-c", "copy",
        final_movie_path
    ]
    
    try:
        subprocess.run(ffmpeg_cmd, check=True)
        print(f"\n[BATCH PROCESSOR] SUCCESS! Final stitched movie created at:\n{final_movie_path}")
    except subprocess.CalledProcessError as e:
        print(f"\n[BATCH PROCESSOR] ERROR: Failed to stitch videos. FFmpeg returned code {e.returncode}")

if __name__ == "__main__":
    main()
