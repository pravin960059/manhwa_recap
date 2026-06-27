"""
Test Runner: Solo Leveling Chapters 1-2
- Monitors pipeline progress
- Validates output accuracy at each stage
- Reports metrics: panel count, script quality, audio duration, SEO metadata
"""
import os
import json
import time
import subprocess
import sys
from datetime import datetime

def load_settings():
    with open("config/settings.json", "r") as f:
        return json.load(f)

def check_file_exists(path, description):
    """Check if file exists and return size."""
    if os.path.exists(path):
        size = os.path.getsize(path)
        return {"exists": True, "size_bytes": size, "size_mb": round(size / 1024 / 1024, 2)}
    return {"exists": False, "error": f"{description} not found at {path}"}

def validate_ocr(ocr_file):
    """Validate OCR output accuracy."""
    if not os.path.exists(ocr_file):
        return {"valid": False, "error": "OCR file missing"}
    
    with open(ocr_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    if not isinstance(data, list):
        return {"valid": False, "error": "OCR data should be a list"}
    
    panels_with_text = sum(1 for p in data if p.get("ocr_text", "").strip())
    panels_with_emotion = sum(1 for p in data if p.get("emotion_type"))
    avg_text_length = sum(len(p.get("ocr_text", "")) for p in data) / max(len(data), 1)
    
    return {
        "valid": True,
        "total_panels": len(data),
        "panels_with_text": panels_with_text,
        "panels_with_emotion": panels_with_emotion,
        "avg_text_length": round(avg_text_length, 1),
        "coverage_pct": round(panels_with_text / max(len(data), 1) * 100, 1)
    }

def validate_script(script_file):
    """Validate script quality and Gen Z voice compliance."""
    if not os.path.exists(script_file):
        return {"valid": False, "error": "Script file missing"}
    
    with open(script_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    script = data.get("script", [])
    if not script:
        return {"valid": False, "error": "Empty script"}
    
    # Check section distribution
    sections = {"hook": 0, "body": 0, "cliffhanger": 0}
    for panel in script:
        sec = panel.get("section", "body")
        sections[sec] = sections.get(sec, 0) + 1
    
    # Check word count
    total_words = sum(len(p.get("narration", "").split()) for p in script if not p.get("skip"))
    
    # Check for Gen Z markers (informal voice)
    gen_z_markers = ["gonna", "wanna", "kinda", "sorta", "literally", "lowkey", "highkey", "fr", "ngl", "tbh"]
    narration_text = " ".join(p.get("narration", "").lower() for p in script)
    gen_z_count = sum(narration_text.count(m) for m in gen_z_markers)
    
    # Check for duplicate detection
    duplications = 0
    for i, p1 in enumerate(script):
        for p2 in script[i+1:i+5]:
            if p1.get("narration") and p2.get("narration"):
                if p1["narration"] == p2["narration"]:
                    duplications += 1
    
    return {
        "valid": True,
        "total_panels": len(script),
        "sections": sections,
        "total_words": total_words,
        "estimated_duration_min": round(total_words / 150, 1),  # 150 WPM
        "gen_z_markers": gen_z_count,
        "voice_score": "good" if gen_z_count >= 3 else "needs_more_casual",
        "duplications": duplications,
        "duplicate_free": duplications == 0
    }

def validate_audio(audio_dir):
    """Validate audio files."""
    if not os.path.exists(audio_dir):
        return {"valid": False, "error": "Audio directory missing"}
    
    audio_files = [f for f in os.listdir(audio_dir) if f.endswith(".wav")]
    if not audio_files:
        return {"valid": False, "error": "No WAV files found"}
    
    total_duration = 0
    try:
        import soundfile as sf
        for f in audio_files:
            _, sample_rate = sf.read(os.path.join(audio_dir, f))
            duration = len(sf.read(os.path.join(audio_dir, f))[0]) / sample_rate
            total_duration += duration
    except Exception as e:
        return {"valid": False, "error": f"Audio read error: {e}"}
    
    return {
        "valid": True,
        "file_count": len(audio_files),
        "total_duration_sec": round(total_duration, 1),
        "total_duration_min": round(total_duration / 60, 2),
        "avg_file_duration_sec": round(total_duration / max(len(audio_files), 1), 1)
    }

def validate_seo(seo_file):
    """Validate SEO metadata."""
    if not os.path.exists(seo_file):
        return {"valid": False, "error": "SEO file missing"}
    
    with open(seo_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    required = ["title", "description", "tags", "timestamps"]
    missing = [k for k in required if k not in data]
    
    title_len = len(data.get("title", ""))
    desc_len = len(data.get("description", ""))
    
    return {
        "valid": len(missing) == 0,
        "missing_fields": missing,
        "title": data.get("title", ""),
        "title_length": title_len,
        "title_optimal": 30 <= title_len <= 60,
        "description_length": desc_len,
        "description_optimal": desc_len >= 150,
        "tag_count": len(data.get("tags", [])),
        "timestamp_count": len(data.get("timestamps", []))
    }

def validate_thumbnail(thumb_file):
    """Validate thumbnail."""
    if not os.path.exists(thumb_file):
        return {"valid": False, "error": "Thumbnail missing"}
    
    size = os.path.getsize(thumb_file)
    try:
        from PIL import Image
        with Image.open(thumb_file) as img:
            return {
                "valid": True,
                "size_bytes": size,
                "size_mb": round(size / 1024 / 1024, 2),
                "dimensions": f"{img.width}x{img.height}",
                "aspect_ratio": round(img.width / img.height, 2),
                "is_16_9": 1.7 <= img.width / img.height <= 1.8
            }
    except Exception as e:
        return {"valid": False, "error": f"Image read error: {e}"}

def validate_video(video_file):
    """Validate final video."""
    if not os.path.exists(video_file):
        return {"valid": False, "error": "Video missing"}
    
    size = os.path.getsize(video_file)
    try:
        import subprocess
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,duration,codec_name",
             "-of", "json", video_file],
            capture_output=True, text=True
        )
        info = json.loads(result.stdout)
        stream = info.get("streams", [{}])[0]
        
        return {
            "valid": True,
            "size_bytes": size,
            "size_mb": round(size / 1024 / 1024, 2),
            "duration_sec": float(stream.get("duration", 0)),
            "resolution": f"{stream.get('width', '?')}x{stream.get('height', '?')}",
            "codec": stream.get("codec_name", "unknown")
        }
    except Exception as e:
        return {"valid": False, "error": f"Video probe error: {e}"}

def run_test(manhwa_name, start_url, chapters):
    """Run full pipeline test and collect metrics."""
    print("=" * 60)
    print(f"TEST: {manhwa_name} - Chapters {chapters}")
    print(f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)
    
    results = {
        "manhwa": manhwa_name,
        "chapters": chapters,
        "start_url": start_url,
        "start_time": datetime.now().isoformat(),
        "stages": {}
    }
    
    # Run orchestrator
    cmd = [
        sys.executable, "agents/orchestrator.py",
        "--url", start_url,
        "--project", manhwa_name,
        "--chapter", str(chapters[0])
    ]
    
    print(f"\n[TEST] Running orchestrator...")
    print(f"[TEST] Command: {' '.join(cmd)}\n")
    
    start_time = time.time()
    
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=600  # 10 minute timeout
        )
        
        elapsed = time.time() - start_time
        results["elapsed_sec"] = round(elapsed, 1)
        results["elapsed_min"] = round(elapsed / 60, 2)
        
        if proc.returncode != 0:
            results["success"] = False
            results["error"] = proc.stderr
            print(f"\n[TEST] FAILED: {proc.stderr}")
            return results
        
        results["success"] = True
        results["stdout_lines"] = len(proc.stdout.splitlines())
        
    except subprocess.TimeoutExpired:
        results["success"] = False
        results["error"] = "Timeout after 10 minutes"
        return results
    except Exception as e:
        results["success"] = False
        results["error"] = str(e)
        return results
    
    # Validate outputs
    config = load_settings()
    proj_dir = config.get("active_project_dir", f"workspace/projects/{manhwa_name}/chapter_{chapters[0]}")
    
    print(f"\n[TEST] Validating outputs for {proj_dir}...")
    
    # OCR
    ocr_file = os.path.join(proj_dir, "ocr_raw.json")
    results["stages"]["ocr"] = validate_ocr(ocr_file)
    
    # Script
    script_file = os.path.join(proj_dir, "final_script.json")
    results["stages"]["script"] = validate_script(script_file)
    
    # Audio
    audio_dir = os.path.join(proj_dir, "audio")
    results["stages"]["audio"] = validate_audio(audio_dir)
    
    # Subtitles
    sub_file = os.path.join(proj_dir, "subtitles.ass")
    results["stages"]["subtitles"] = check_file_exists(sub_file, "Subtitles file")
    
    # Video
    video_file = os.path.join(proj_dir, "final_video.mp4")
    results["stages"]["video"] = validate_video(video_file)
    
    # Thumbnail
    thumb_file = os.path.join(proj_dir, "thumbnail.png")
    results["stages"]["thumbnail"] = validate_thumbnail(thumb_file)
    
    # SEO
    seo_file = os.path.join(proj_dir, "seo_metadata.json")
    results["stages"]["seo"] = validate_seo(seo_file)
    
    # Upload
    state_file = "workspace/orchestrator_state.json"
    if os.path.exists(state_file):
        with open(state_file, "r") as f:
            state = json.load(f)
            results["upload_url"] = state.get("upload_url", "not_set")
    
    results["end_time"] = datetime.now().isoformat()
    
    # Summary
    print("\n" + "=" * 60)
    print("TEST RESULTS SUMMARY")
    print("=" * 60)
    print(f"Manhwa: {manhwa_name}")
    print(f"Chapters: {chapters}")
    print(f"Elapsed: {results['elapsed_min']} min")
    print(f"Success: {results['success']}")
    
    print("\n--- Stage Accuracy ---")
    for stage, metrics in results["stages"].items():
        if isinstance(metrics, dict):
            valid = metrics.get("valid", "N/A")
            print(f"  {stage}: {'✓' if valid else '✗'} {metrics}")
    
    print("\n--- Script Quality ---")
    if "script" in results["stages"] and results["stages"]["script"].get("valid"):
        s = results["stages"]["script"]
        print(f"  Words: {s['total_words']} ({s['estimated_duration_min']} min @ 150 WPM)")
        print(f"  Sections: {s['sections']}")
        print(f"  Gen Z voice: {s['voice_score']} ({s['gen_z_markers']} markers)")
        print(f"  Duplicate-free: {s['duplicate_free']}")
    
    print("\n--- Audio Quality ---")
    if "audio" in results["stages"] and results["stages"]["audio"].get("valid"):
        a = results["stages"]["audio"]
        print(f"  Files: {a['file_count']}")
        print(f"  Duration: {a['total_duration_min']} min")
    
    print("\n--- SEO Quality ---")
    if "seo" in results["stages"] and results["stages"]["seo"].get("valid"):
        seo = results["stages"]["seo"]
        print(f"  Title: {seo['title']}")
        print(f"  Title length: {seo['title_length']} (optimal: 30-60)")
        print(f"  Tags: {seo['tag_count']}")
    
    print("\n" + "=" * 60)
    
    # Save results
    os.makedirs("workspace/test_results", exist_ok=True)
    result_file = f"workspace/test_results/solo_leveling_ch{chapters[0]}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(result_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, default=str)
    
    print(f"[TEST] Results saved to: {result_file}")
    
    return results


if __name__ == "__main__":
    # Solo Leveling Chapter 1 URL (example - replace with actual URL)
    # Using a common manhwa reading site format
    test_url = "https://flamescans.org/series/solo-leveling/"  # Replace with actual chapter 1 URL
    
    print("WARNING: Update test_url with actual Solo Leveling Chapter 1 URL")
    print("Current placeholder: " + test_url)
    print("\nStarting test in 3 seconds... (Ctrl+C to cancel)\n")
    time.sleep(3)
    
    results = run_test(
        manhwa_name="Solo Leveling",
        start_url=test_url,
        chapters=[1]
    )
    
    sys.exit(0 if results.get("success") else 1)