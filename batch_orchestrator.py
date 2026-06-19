import os
import sys
import json
import re
import time
import argparse
import subprocess
import concurrent.futures

def process_chapter(chapter, base_url, project, project_dir, vlm_rpm):
    """Process a single chapter through the agentic pipeline."""
    t0 = time.time()
    print(f"\n{'='*80}\n[BATCH] STARTING CHAPTER {chapter}\n{'='*80}")
    url = base_url.replace("{chapter}", str(chapter))
    
    cmd = [
        sys.executable, "-u", "agentic_orchestrator.py",
        "--url", url,
        "--project", project,
        "--chapter", str(chapter),
        "--vlm-rpm", str(vlm_rpm)
    ]
    
    res = subprocess.run(cmd)
    elapsed = time.time() - t0
    
    if res.returncode != 0:
        return chapter, False, f"Pipeline failed ({elapsed:.0f}s)", elapsed
        
    chapter_video = os.path.join(project_dir, f"chapter_{chapter}", "final_video.mp4")
    if not os.path.exists(chapter_video):
        return chapter, False, f"final_video.mp4 not found ({elapsed:.0f}s)", elapsed
        
    return chapter, True, chapter_video, elapsed


def concatenate_ffmpeg(video_files_ordered, output_path, project_dir):
    """Concatenate chapter videos using FFmpeg concat demuxer (stream copy, no re-encode).
    
    Near-instant because it copies streams without re-encoding.
    Zero quality loss.
    """
    print(f"\n{'='*80}\n[BATCH] CONCATENATING {len(video_files_ordered)} CHAPTERS (FFmpeg stream copy)\n{'='*80}")
    t0 = time.time()
    
    # Write concat list
    concat_list = os.path.join(project_dir, "_concat_list.txt")
    with open(concat_list, "w", encoding="utf-8") as f:
        for vf in video_files_ordered:
            abs_path = os.path.abspath(vf).replace('\\', '/')
            f.write(f"file '{abs_path}'\n")
    
    ffmpeg_cmd = [
        "ffmpeg", "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", concat_list,
        "-c", "copy",
        output_path
    ]
    
    result = subprocess.run(ffmpeg_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    
    # Cleanup temp file
    try:
        os.remove(concat_list)
    except OSError:
        pass
    
    elapsed = time.time() - t0
    
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg concat failed (code {result.returncode}): {result.stderr.decode(errors='replace')[:500]}")
    
    print(f"[BATCH] Concatenation completed in {elapsed:.1f}s")
    return output_path


def generate_seo_metadata(scripts_text, project_name):
    """Generate YouTube SEO metadata using NVIDIA NIM LLM."""
    fallback = {
        "title": f"{project_name.replace('-', ' ').title()} - Full Movie | Manhwa Recap",
        "description": f"Full Manhwa recap of {project_name.replace('-', ' ').title()}.\n\nEnjoy the cinematic recap!",
        "tags": "manhwa,manga,recap,anime"
    }
    
    try:
        import dotenv
        dotenv.load_dotenv(".env")
    except ImportError:
        pass

    config_path = "config/settings.json"
    api_key = os.environ.get("NVIDIA_API_KEY") or os.environ.get("NIM_API_KEY")
    if not api_key and os.path.exists(config_path):
        try:
            with open(config_path, "r") as f:
                config = json.load(f)
                api_key = api_key or config.get("nim_api_key")
        except Exception:
            pass
            
    if not api_key:
        print("[BATCH] Missing NVIDIA API Key. Using fallback SEO metadata.")
        return fallback
    
    os.environ["NVIDIA_API_KEY"] = api_key

    try:
        from langchain_nvidia_ai_endpoints import ChatNVIDIA
        from langchain_core.messages import SystemMessage, HumanMessage
    except ImportError as exc:
        print(f"[BATCH] SEO dependencies not available: {exc}. Using fallback.")
        return fallback

    try:
        llm = ChatNVIDIA(
            model="nvidia/llama-3.3-nemotron-super-49b-v1.5",
            temperature=0.7,
            top_p=0.95,
            max_completion_tokens=1024
        )
        
        prompt = (
            "You are an expert YouTube SEO manager. Based on the following manga recap script, "
            "generate a viral YouTube Title, an SEO-optimized description, and a comma-separated list of tags. "
            "Return the result EXACTLY in this JSON format: {\"title\": \"...\", \"description\": \"...\", \"tags\": \"...\"}"
        )
        
        response = llm.invoke([
            SystemMessage(content=prompt),
            HumanMessage(content=scripts_text[:15000])
        ])
        
        json_match = re.search(r'\{.*\}', response.content, re.DOTALL)
        if json_match:
            seo_data = json.loads(json_match.group(0))
            return {
                "title": seo_data.get("title", fallback["title"]),
                "description": seo_data.get("description", fallback["description"]),
                "tags": seo_data.get("tags", fallback["tags"])
            }
        else:
            raise ValueError("Failed to parse JSON from LLM response")
            
    except Exception as e:
        print(f"[BATCH] SEO Generation Failed: {e}. Using fallback metadata.")
        return fallback


def upload_to_youtube(video_path, seo_data, subtitle_path=None):
    """Upload video to YouTube using youtube_uploader.py."""
    print(f"\n{'='*80}\n[BATCH] UPLOADING TO YOUTUBE\n{'='*80}")
    print(f"[BATCH] Title: {seo_data['title']}")
    
    cmd = [
        sys.executable, "-u", "youtube_uploader.py",
        "--file", video_path,
        "--title", seo_data["title"],
        "--description", seo_data["description"],
    ]
    
    if subtitle_path and os.path.exists(subtitle_path):
        cmd.extend(["--subtitle", subtitle_path])
    
    try:
        result = subprocess.run(cmd, timeout=600)  # 10 min timeout for upload
        if result.returncode == 0:
            print("[BATCH] YouTube upload completed successfully!")
            return True
        else:
            print(f"[BATCH] YouTube upload failed (code {result.returncode})")
            return False
    except subprocess.TimeoutExpired:
        print("[BATCH] YouTube upload timed out after 10 minutes")
        return False
    except Exception as e:
        print(f"[BATCH] YouTube upload error: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(description="Run the agentic pipeline for multiple chapters, concatenate, and upload to YouTube.")
    parser.add_argument("--base-url", required=True, help="Base URL format, e.g., 'https://asuracomic.net/manga/infinite-mage-chapter-{chapter}'")
    parser.add_argument("--project", required=True, help="Project Name")
    parser.add_argument("--start", required=True, type=int, help="Start Chapter Number")
    parser.add_argument("--end", required=True, type=int, help="End Chapter Number")
    parser.add_argument("--workers", type=int, default=3, help="Max parallel chapter workers (default: 3)")
    parser.add_argument("--global-rpm", type=int, default=40, help="Global NIM API RPM limit (divided by workers)")
    parser.add_argument("--no-upload", action="store_true", help="Skip YouTube upload")
    parser.add_argument("--no-seo", action="store_true", help="Skip AI SEO generation")
    args = parser.parse_args()

    batch_start = time.time()
    project_dir = os.path.join("workspace", "projects", args.project).replace("\\", "/")
    
    # -----------------------------------------------------------------------
    # Phase 1: Process chapters in parallel
    # -----------------------------------------------------------------------
    print(f"\n[BATCH] Processing chapters {args.start}-{args.end} with {args.workers} parallel workers")
    
    video_files = {}
    chapter_timings = {}
    
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers) as executor:
        vlm_rpm = max(1, args.global_rpm // args.workers)
        print(f"[BATCH] Global RPM: {args.global_rpm} | Workers: {args.workers} -> Allocating {vlm_rpm} RPM per chapter.")
        
        futures = {
            executor.submit(process_chapter, c, args.base_url, args.project, project_dir, vlm_rpm): c
            for c in range(args.start, args.end + 1)
        }
        
        for future in concurrent.futures.as_completed(futures):
            chapter, success, result, elapsed = future.result()
            chapter_timings[chapter] = elapsed
            
            if not success:
                print(f"[BATCH] ERROR: Chapter {chapter} failed: {result}. Aborting batch.")
                sys.exit(1)
            video_files[chapter] = result
            print(f"[BATCH] SUCCESS: Chapter {chapter} completed in {elapsed:.0f}s ({elapsed/60:.1f} min)")
            
    # Sort by chapter order
    video_files_ordered = [video_files[c] for c in range(args.start, args.end + 1)]

    # -----------------------------------------------------------------------
    # Phase 2: Concatenate with FFmpeg (stream copy — near instant)
    # -----------------------------------------------------------------------
    output_path = os.path.join(project_dir,
        f"Chapters_{args.start}_to_{args.end}_Full.mp4").replace("\\", "/")
    
    try:
        concatenate_ffmpeg(video_files_ordered, output_path, project_dir)
    except RuntimeError as e:
        print(f"[BATCH] FATAL: {e}")
        sys.exit(1)
    
    # -----------------------------------------------------------------------
    # Phase 3: Collect scripts for SEO
    # -----------------------------------------------------------------------
    scripts = []
    for c in range(args.start, args.end + 1):
        script_path = os.path.join(project_dir, f"chapter_{c}", "final_script.txt")
        if os.path.exists(script_path):
            with open(script_path, "r", encoding="utf-8") as f:
                scripts.append(f"Chapter {c}:\n{f.read()}")
    
    # -----------------------------------------------------------------------
    # Phase 4: AI SEO metadata generation
    # -----------------------------------------------------------------------
    if not args.no_seo and scripts:
        print("\n[BATCH] Generating AI-Driven SEO Metadata...")
        seo_data = generate_seo_metadata("\n\n".join(scripts), args.project)
    else:
        seo_data = {
            "title": f"{args.project.replace('-', ' ').title()} - Chapters {args.start}-{args.end} | Manhwa Recap",
            "description": f"Full Manhwa recap of {args.project.replace('-', ' ').title()} chapters {args.start} to {args.end}.",
            "tags": "manhwa,manga,recap,anime"
        }
    
    # Save SEO data
    seo_path = os.path.join(project_dir, "seo_metadata.json")
    with open(seo_path, "w", encoding="utf-8") as f:
        json.dump(seo_data, f, indent=2, ensure_ascii=False)
    print(f"[BATCH] SEO metadata saved to {seo_path}")
    
    # -----------------------------------------------------------------------
    # Phase 5: YouTube upload
    # -----------------------------------------------------------------------
    if not args.no_upload:
        # Look for subtitles (use first chapter's as representative)
        subtitle_path = None
        for c in range(args.start, args.end + 1):
            sub = os.path.join(project_dir, f"chapter_{c}", "subtitles.ass")
            if os.path.exists(sub):
                subtitle_path = sub
                break
        
        upload_to_youtube(output_path, seo_data, subtitle_path)
    else:
        print("[BATCH] YouTube upload skipped (--no-upload flag)")
    
    # -----------------------------------------------------------------------
    # Summary
    # -----------------------------------------------------------------------
    total_time = time.time() - batch_start
    print(f"\n{'='*80}")
    print(f"[BATCH] ALL DONE!")
    print(f"{'='*80}")
    print(f"  Master video: {output_path}")
    print(f"  Total chapters: {args.end - args.start + 1}")
    print(f"  Total time: {total_time:.0f}s ({total_time/60:.1f} min)")
    print(f"\n  Per-chapter timings:")
    for c in sorted(chapter_timings.keys()):
        t = chapter_timings[c]
        print(f"    Chapter {c}: {t:.0f}s ({t/60:.1f} min)")
    avg = sum(chapter_timings.values()) / max(len(chapter_timings), 1)
    print(f"  Average per chapter: {avg:.0f}s ({avg/60:.1f} min)")
    print(f"{'='*80}")


if __name__ == "__main__":
    main()
