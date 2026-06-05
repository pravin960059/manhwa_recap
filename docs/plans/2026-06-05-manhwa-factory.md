# Manhwa Video Factory Implementation Plan

> **For Antigravity:** REQUIRED SUB-SKILL: Use executing-plans to implement this plan task-by-task.

**Goal:** Build an automated pipeline in Python to convert Manhwa PDFs into voice-narrated videos with subtitles and Ken Burns effects, ready for YouTube.

**Architecture:** A multi-agent sequential pipeline consisting of 5 isolated agents managed by a master runner script. Visual and audio components are combined using FFmpeg.

**Tech Stack:** Python, PyMuPDF, EasyOCR, OpenAI/Nvidia NIM API, Edge-TTS, faster-whisper, FFmpeg, Git, Graphify, GitNexus.

---

### Task 1: Git Initialization

**Files:**
- Modify: Root workspace

**Step 1: Initialize Git Repository**
Run: `git init` in the root workspace `E:\cp_projects\manhwa`.
Expected: `Initialized empty Git repository in E:/cp_projects/manhwa/.git/`

**Step 2: Create .gitignore**
Create: `.gitignore` containing Python and workspace temporary directories.
```gitignore
__pycache__/
*.pyc
workspace/
output/
input/source.pdf
input/bg_music.mp3
config/settings.json
graphify-out/
.gitnexus/
node_modules/
.env
```

**Step 3: Commit initial files**
Run: `git add .gitignore MANHWA_FACTORY_OPENCODE_PROMPT.md && git commit -m "chore: initial commit with gitignore and prompt"`

---

### Task 2: Folder Structure and Requirements

**Files:**
- Create: `requirements.txt`

**Step 1: Create directories**
Create directories: `input`, `workspace`, `output`, `config`, `agents`, `docs/plans` (if they don't already exist).

**Step 2: Create requirements.txt**
Create: `requirements.txt` with the following dependencies:
```text
pymupdf>=1.23.0
easyocr>=1.7.0
openai>=1.0.0
edge-tts>=6.1.9
faster-whisper>=0.10.0
moviepy>=1.0.3
Pillow>=10.0.0
ffmpeg-python>=0.2.0
tqdm>=4.66.0
python-dotenv>=1.0.0
requests>=2.31.0
```

**Step 3: Commit**
Run: `git add requirements.txt && git commit -m "feat: add requirements.txt"`

---

### Task 3: Create settings config

**Files:**
- Create: `config/settings.json`

**Step 1: Create config/settings.json**
Create: `config/settings.json` containing default configuration settings.
```json
{
  "nim_api_key": "YOUR_NVIDIA_NIM_API_KEY_HERE",
  "nim_base_url": "https://integrate.api.nvidia.com/v1",
  "nim_llm_model": "nvidia/llama-3.1-nemotron-70b-instruct",
  "tts_engine": "edge-tts",
  "edge_tts_voice": "en-US-GuyNeural",
  "video_format": "landscape",
  "video_resolution": "1920x1080",
  "bgm_volume": 0.12,
  "ken_burns_zoom_rate": 0.0003,
  "output_fps": 30,
  "manga_genre": "action",
  "channel_name": "YourChannelName"
}
```

---

### Task 4: Create Agent 1 (PDF Extractor)

**Files:**
- Create: `agents/agent1_extractor.py`

**Step 1: Implement PDF Panel Extractor + OCR**
Create: `agents/agent1_extractor.py` as specified in the build prompt.
```python
"""
AGENT 1: PDF Panel Extractor + OCR
- Renders each PDF page as high-res PNG
- Runs EasyOCR on each panel
- Outputs: workspace/panels/*.png + workspace/ocr_raw.txt
"""

import fitz  # PyMuPDF
import easyocr
import os
import json
from pathlib import Path
from tqdm import tqdm

def run(pdf_path: str, output_dir: str = "workspace/panels", ocr_output: str = "workspace/ocr_raw.txt"):
    print("[AGENT 1] Starting PDF extraction...")
    
    os.makedirs(output_dir, exist_ok=True)
    doc = fitz.open(pdf_path)
    reader = easyocr.Reader(['en'], gpu=False)  # Set gpu=True if CUDA is available
    
    all_text = []
    panel_paths = []
    
    for page_num in tqdm(range(len(doc)), desc="Extracting panels"):
        page = doc[page_num]
        
        # Render at 300 DPI for sharp 1080p output
        mat = fitz.Matrix(300 / 72, 300 / 72)
        pix = page.get_pixmap(matrix=mat)
        
        panel_name = f"panel_{str(page_num + 1).zfill(3)}.png"
        panel_path = os.path.join(output_dir, panel_name)
        pix.save(panel_path)
        panel_paths.append(panel_path)
        
        # OCR: extract all text from this panel
        results = reader.readtext(panel_path, detail=0)
        page_text = " ".join(results).strip()
        
        if page_text:
            all_text.append(f"[PANEL {page_num + 1}] {page_text}")
    
    # Save raw OCR dump
    with open(ocr_output, "w", encoding="utf-8") as f:
        f.write("\n".join(all_text))
    
    print(f"[AGENT 1] Extracted {len(doc)} panels → {output_dir}")
    print(f"[AGENT 1] OCR saved → {ocr_output}")
    doc.close()
    return panel_paths, ocr_output

if __name__ == "__main__":
    run("input/source.pdf")
```

**Step 2: Commit**
Run: `git add agents/agent1_extractor.py && git commit -m "feat: implement Agent 1 PDF extractor"`

---

### Task 5: Create Agent 2 (NIM Scriptwriter)

**Files:**
- Create: `agents/agent2_scriptwriter.py`

**Step 1: Implement Scriptwriter**
Create: `agents/agent2_scriptwriter.py` using OpenAI client connected to NVIDIA NIM endpoint.
```python
"""
AGENT 2: NVIDIA NIM LLM Script Generator
- Reads raw OCR text
- Sends to NVIDIA NIM LLM with a cinematic narration prompt
- Outputs: workspace/final_script.txt
"""

import json
from openai import OpenAI
from pathlib import Path

def load_config():
    with open("config/settings.json") as f:
        return json.load(f)

SYSTEM_PROMPT = """You are a professional YouTube Manhwa narrator and scriptwriter.
Your job is to transform raw, fragmented comic book dialogue into a smooth, 
cinematic third-person narration script for a YouTube video.

RULES:
1. Convert all dialogue/text into flowing third-person narration
2. Start with a POWERFUL hook that makes viewers stay (first 10 seconds are critical)
3. Use dramatic pacing — short punchy sentences during action, longer ones for drama
4. Add world-building descriptions between dialogue panels
5. End each section with a cliffhanger or suspense beat
6. Write ONLY the narration text — no stage directions, no timestamps, no labels
7. Aim for 800-1200 words total (yields 5-8 minutes of video)
8. Make it feel like an audiobook, not a comic book summary"""

def run(ocr_file: str = "workspace/ocr_raw.txt", output_file: str = "workspace/final_script.txt"):
    print("[AGENT 2] Generating script with NVIDIA NIM LLM...")
    
    config = load_config()
    
    with open(ocr_file, "r", encoding="utf-8") as f:
        raw_text = f.read()
    
    client = OpenAI(
        base_url=config["nim_base_url"],
        api_key=config["nim_api_key"]
    )
    
    user_prompt = f"""Transform this raw manhwa panel dialogue into a cinematic narration script:

---RAW DIALOGUE---
{raw_text}
---END---

Write the complete narration script now. Start with a strong hook."""
    
    response = client.chat.completions.create(
        model=config["nim_llm_model"],
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt}
        ],
        temperature=0.8,
        max_tokens=2000
    )
    
    script = response.choices[0].message.content.strip()
    
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(script)
    
    print(f"[AGENT 2] Script generated — {len(script.split())} words → {output_file}")
    return output_file

if __name__ == "__main__":
    run()
```

**Step 2: Commit**
Run: `git add agents/agent2_scriptwriter.py && git commit -m "feat: implement Agent 2 NIM scriptwriter"`

---

### Task 6: Create Agent 3 (Voice generator)

**Files:**
- Create: `agents/agent3_voice.py`

**Step 1: Implement Voice Generator**
Create: `agents/agent3_voice.py` utilizing `edge-tts` to generate the narration MP3.
```python
"""
AGENT 3: Text-to-Speech Voice Generator
- Primary: Edge-TTS (Microsoft, completely free, high quality)
- Outputs: workspace/narration.mp3
"""

import asyncio
import edge_tts
import json
import os

def load_config():
    with open("config/settings.json") as f:
        return json.load(f)

async def generate_voice_async(text: str, voice: str, output_path: str):
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(output_path)

def run(script_file: str = "workspace/final_script.txt", output_file: str = "workspace/narration.mp3"):
    print("[AGENT 3] Generating voice narration...")
    
    config = load_config()
    
    with open(script_file, "r", encoding="utf-8") as f:
        script_text = f.read()
    
    voice = config.get("edge_tts_voice", "en-US-GuyNeural")
    
    asyncio.run(generate_voice_async(script_text, voice, output_file))
    
    print(f"[AGENT 3] Voice generated → {output_file}")
    return output_file

if __name__ == "__main__":
    run()
```

**Step 2: Commit**
Run: `git add agents/agent3_voice.py && git commit -m "feat: implement Agent 3 Edge-TTS voice generator"`

---

### Task 7: Create Agent 4 (Subtitles)

**Files:**
- Create: `agents/agent4_subtitles.py`

**Step 1: Implement Subtitle Generator**
Create: `agents/agent4_subtitles.py` utilizing local `faster-whisper`.
```python
"""
AGENT 4: Whisper Subtitle Generator
- Transcribes narration.mp3 → subtitles.srt (frame-accurate timestamps)
- Uses faster-whisper (local, no API cost)
"""

from faster_whisper import WhisperModel
import os

def format_timestamp(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def run(audio_file: str = "workspace/narration.mp3", output_file: str = "workspace/subtitles.srt"):
    print("[AGENT 4] Generating subtitles with Whisper...")
    
    # If no GPU is available, fallback to cpu and int8
    try:
        model = WhisperModel("small", device="cuda", compute_type="float16")
    except Exception:
        print("[AGENT 4] CUDA not available, running on CPU...")
        model = WhisperModel("small", device="cpu", compute_type="int8")
    
    segments, info = model.transcribe(audio_file, beam_size=5)
    
    srt_lines = []
    for i, segment in enumerate(segments, start=1):
        start = format_timestamp(segment.start)
        end = format_timestamp(segment.end)
        text = segment.text.strip()
        srt_lines.append(f"{i}\n{start} --> {end}\n{text}\n")
    
    with open(output_file, "w", encoding="utf-8") as f:
        f.write("\n".join(srt_lines))
    
    print(f"[AGENT 4] Subtitles saved → {output_file}")
    return output_file

if __name__ == "__main__":
    run()
```

**Step 2: Commit**
Run: `git add agents/agent4_subtitles.py && git commit -m "feat: implement Agent 4 Whisper subtitle generator"`

---

### Task 8: Create Agent 5 (Compiler)

**Files:**
- Create: `agents/agent5_compiler.py`

**Step 1: Implement Compiler**
Create: `agents/agent5_compiler.py` using standard subprocess calling FFmpeg.
```python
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
```

**Step 2: Commit**
Run: `git add agents/agent5_compiler.py && git commit -m "feat: implement Agent 5 video compiler"`

---

### Task 9: Create Pipeline Runner

**Files:**
- Create: `agents/__init__.py`
- Create: `run_pipeline.py`

**Step 1: Create agents/__init__.py**
Create: `agents/__init__.py` (empty file) to make the directory a Python package.

**Step 2: Create run_pipeline.py**
Create: `run_pipeline.py` to run all agents sequentially.
```python
"""
MASTER PIPELINE RUNNER
Usage: python run_pipeline.py --pdf input/source.pdf
"""

import argparse
import sys
import os
import time
import shutil

def main():
    parser = argparse.ArgumentParser(description="Manhwa Video Factory Pipeline")
    parser.add_argument("--pdf", required=True, help="Path to input manhwa PDF")
    parser.add_argument("--skip-ocr", action="store_true", help="Skip extraction if panels already exist")
    parser.add_argument("--skip-script", action="store_true", help="Skip NIM script if final_script.txt exists")
    parser.add_argument("--shorts", action="store_true", help="Output 9:16 vertical format for Shorts")
    args = parser.parse_args()

    if not os.path.exists(args.pdf):
        print(f"ERROR: PDF not found at {args.pdf}")
        sys.exit(1)

    start_time = time.time()
    
    print("\n" + "="*50)
    print("  MANHWA VIDEO FACTORY — STARTING PIPELINE")
    print("="*50 + "\n")

    # If Shorts mode, update config
    if args.shorts:
        import json
        with open("config/settings.json", "r+") as f:
            config = json.load(f)
            config["video_resolution"] = "1080x1920"
            config["video_format"] = "shorts"
            f.seek(0)
            json.dump(config, f, indent=2)
            f.truncate()
        print("[CONFIG] Switched to Shorts mode (9:16 vertical)")

    # Clean workspace (unless skipping)
    if not args.skip_ocr:
        if os.path.exists("workspace/panels"):
            shutil.rmtree("workspace/panels")
        os.makedirs("workspace/panels", exist_ok=True)

    from agents import agent1_extractor, agent2_scriptwriter, agent3_voice, agent4_subtitles, agent5_compiler

    # AGENT 1
    if not args.skip_ocr:
        panels, ocr_file = agent1_extractor.run(args.pdf)
    else:
        print("[SKIP] Using existing panels and OCR")

    # AGENT 2
    if not args.skip_script:
        script_file = agent2_scriptwriter.run()
    else:
        print("[SKIP] Using existing script")

    # AGENT 3
    agent3_voice.run()

    # AGENT 4
    agent4_subtitles.run()

    # AGENT 5
    agent5_compiler.run()

    elapsed = time.time() - start_time
    print(f"\n{'='*50}")
    print(f"  PIPELINE COMPLETE in {elapsed/60:.1f} minutes")
    print(f"  Video ready: output/final_video.mp4")
    print(f"{'='*50}\n")

if __name__ == "__main__":
    main()
```

**Step 3: Commit**
Run: `git add agents/__init__.py run_pipeline.py && git commit -m "feat: implement run_pipeline.py and agents package"`

---

### Task 10: Run Graphify integration

**Files:**
- Modify: Root workspace

**Step 1: Install Graphify hook and settings**
Run: `graphify antigravity install`
Expected: Graphify rules/workflows installed in the `.agents/` directory.

Run: `graphify hook install`
Expected: Post-commit/post-checkout hooks set up in `.git/hooks/`.

**Step 2: Generate initial graph**
Run: `graphify update .`
Expected: `graphify-out/graph.json` generated.

**Step 3: Commit Graphify configurations**
Run: `git add .agents/ && git commit -m "chore: integrate Graphify hooks and configurations"`

---

### Task 11: Run GitNexus integration

**Files:**
- Modify: Root workspace

**Step 1: Run GitNexus setup**
Run: `npx gitnexus setup`
Expected: GitNexus MCP configured.

**Step 2: Run GitNexus analysis**
Run: `npx gitnexus analyze .`
Expected: Codebase indexed successfully under `.gitnexus/` directory.

**Step 3: Commit GitNexus config (if any)**
Run: `git add . && git commit -m "chore: setup and analyze with GitNexus"`
