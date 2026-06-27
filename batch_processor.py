import subprocess
import os
import json
import argparse
import re
import sys

parser = argparse.ArgumentParser()
parser.add_argument("--project", type=str, default="eternally-regressing-knight")
parser.add_argument("--mode", type=str, default="custom")
parser.add_argument("--chapters", type=str, default="1,2,3")
parser.add_argument("--url", type=str, default="")
parser.add_argument("--pdf", type=str, default="")
parser.add_argument("--tasks_file", type=str, default="")
args = parser.parse_args()

project_name = args.project
mode = args.mode

# Determine the list of chapters and their URLs/PDFs
chapter_tasks = [] # list of dicts: {'num': 1, 'url': '...', 'pdf': '...'}

if mode == "custom":
    chapters = [int(x.strip()) for x in args.chapters.split(',') if x.strip()]
    base_url = "https://asurascans.com/comics/eternally-regressing-knight-89829cb7/chapter/"
    for ch in chapters:
        chapter_tasks.append({'num': ch, 'url': f"{base_url}{ch}"})
elif mode == "single":
    # try to extract chapter number from url
    num = 1
    nums = re.findall(r'\d+', args.url)
    if nums: num = int(nums[-1])
    chapter_tasks.append({'num': num, 'url': args.url})
elif mode == "pdf":
    chapter_tasks.append({'num': 1, 'url': args.pdf})
elif mode == "sequence":
    import sys
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    from agents.agent0_scraper import scrape_all_chapters
    urls = scrape_all_chapters(args.url)
    for url in urls:
        num = 1
        nums = re.findall(r'\d+', url)
        if nums: num = int(nums[-1])
        chapter_tasks.append({'num': num, 'url': url})
elif mode == "tasks":
    if os.path.exists(args.tasks_file):
        with open(args.tasks_file, 'r') as f:
            chapter_tasks = json.load(f)

final_videos = []
scripts = []

for task in chapter_tasks:
    ch = task['num']
    url = task['url']
    
    print(f"\n{'='*50}")
    print(f"BATCH PROCESSOR: Starting Chapter {ch}")
    print(f"{'='*50}")
    
    # Run the orchestrator
    cmd = [
        sys.executable, 
        "agents/orchestrator.py", 
        "--url", url, 
        "--project", project_name,
        "--chapter", str(ch)
    ]
    
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        print(f"FAILED on Chapter {ch}. Aborting batch.")
        exit(1)
        
    # Assume the output is always in workspace/projects/{project}/chapter_{ch}/final_video.mp4
    proj_dir = os.path.join("workspace", "projects", project_name, f"chapter_{ch}")
    video_path = os.path.join(proj_dir, "final_video.mp4")
    script_path = os.path.join(proj_dir, "final_script.txt")
    
    if os.path.exists(video_path):
        final_videos.append(video_path)
    else:
        print(f"WARNING: Output video for Chapter {ch} not found at {video_path}!")
        
    if os.path.exists(script_path):
        with open(script_path, "r", encoding="utf-8") as f:
            scripts.append(f"Chapter {ch}:\n{f.read()}")

print(f"\n{'='*50}")
print("BATCH PROCESSOR: All chapters rendered successfully!")
print("Stitching them together into a master compilation...")
print(f"{'='*50}")

# Create ffmpeg concat list
concat_txt = os.path.join("workspace", "projects", project_name, "master_concat.txt")
with open(concat_txt, "w") as f:
    for vid in final_videos:
        vid_abs = os.path.abspath(vid).replace('\\', '/')
        f.write(f"file '{vid_abs}'\n")

master_video = os.path.join("workspace", "projects", project_name, f"{project_name.replace('-', '_')}_chapters_1_to_3.mp4")

ffmpeg_cmd = [
    "ffmpeg", "-y", "-f", "concat", "-safe", "0",
    "-i", concat_txt,
    "-c", "copy",
    master_video
]

try:
    subprocess.run(ffmpeg_cmd, check=True)
    print(f"\nSUCCESS! Master video generated at: {master_video}")
    
    # ---------------------------------------------------------
    # AI-Driven SEO Generation using Nemotron
    # ---------------------------------------------------------
    print("\nGenerating AI-Driven SEO Metadata...")

    config_path = "config/settings.json"
    
    try:
        import dotenv
        dotenv.load_dotenv(".env")
    except ImportError:
        pass

    api_key = os.environ.get("NVIDIA_API_KEY") or os.environ.get("NIM_API_KEY")
    if not api_key and os.path.exists(config_path):
        with open(config_path, "r") as f:
            config = json.load(f)
            api_key = api_key or config.get("nim_api_key")
            
    if not api_key:
        print("Missing NVIDIA API Key. SEO metadata generation skipped.")
        exit(0)
    os.environ["NVIDIA_API_KEY"] = api_key

    try:
        from langchain_nvidia_ai_endpoints import ChatNVIDIA
        from langchain_core.messages import SystemMessage, HumanMessage
    except ImportError as exc:
        print(f"SEO dependencies not available: {exc}. Skipping.")
        exit(0)

    try:
        llm = ChatNVIDIA(
            model="nvidia/llama-3.3-nemotron-super-49b-v1.5",
            temperature=0.7,
            top_p=0.95,
            max_completion_tokens=1024
        )
        
        all_scripts_text = "\n\n".join(scripts)[:15000] # truncate if too long
        prompt = (
            "You are an expert YouTube SEO manager. Based on the following manga recap script, "
            "generate a viral YouTube Title, an SEO-optimized description, and a comma-separated list of tags. "
            "Return the result EXACTLY in this JSON format: {\"title\": \"...\", \"description\": \"...\", \"tags\": \"...\"}"
        )
        
        response = llm.invoke([
            SystemMessage(content=prompt),
            HumanMessage(content=all_scripts_text)
        ])
        
        # Parse JSON from response
        import re
        json_match = re.search(r'\{.*\}', response.content, re.DOTALL)
        if json_match:
            seo_data = json.loads(json_match.group(0))
            title = seo_data.get("title", f"{project_name.replace('-', ' ').title()} - Full Movie")
            description = seo_data.get("description", "Full Manhwa recap.")
            tags = seo_data.get("tags", "")
        else:
            raise ValueError("Failed to parse JSON")
            
    except Exception as e:
        print(f"SEO Generation Failed: {e}. Using fallback metadata.")
        title = f"{project_name.replace('-', ' ').title()} - Full Movie (Chapters 1-3) | Manhwa Recap"
        description = f"Full Manhwa recap of {project_name.replace('-', ' ').title()} chapters 1 to 3.\n\nEnjoy the cinematic recap!"
        tags = "manhwa,manga,recap,anime"

    # Write description to file to pass to script if it has newlines
    desc_file = os.path.join("workspace", "projects", project_name, "desc.txt")
    with open(desc_file, "w", encoding="utf-8") as f:
        f.write(description)
        
    print("\n[PAUSED] YouTube Upload skipped. Video and SEO data are ready for manual review.")
    # upload_cmd = [
    #     "python", "youtube_uploader.py",
    #     "--file", master_video,
    #     "--title", title,
    #     "--description", description # Since argparse might struggle with large newlines, it's risky but we'll try
    # ]
    # # To be safer with large description strings in bash, we just pass the string.
    # subprocess.run(upload_cmd, check=True)
    
except subprocess.CalledProcessError as e:
    print(f"FAILED to stitch or upload master video: {e}")

# Cleanup
try:
    os.remove(concat_txt)
except:
    pass
