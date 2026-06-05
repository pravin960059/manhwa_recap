# OPENCODE BUILD PROMPT: MANHWA VIDEO FACTORY
## PDF → AI Script → Voice → Video → YouTube Income Pipeline

---

> **PURPOSE**: Build an automated Python pipeline that takes any colored Manhwa/Manga PDF,
> extracts its panels, generates a cinematic narration using NVIDIA NIM LLM,
> converts it to voice, adds subtitles, and outputs a YouTube-ready MP4 video.
>
> **TARGET INCOME**: Stable passive YouTube Ad Revenue + Digital Product Sales
> **BUILD TIME**: ~2–3 days for full pipeline
> **COST**: Low — NVIDIA NIM API (you already have) + Edge-TTS (free)

---

## PHASE 0: UNDERSTAND THE FULL FLOW BEFORE CODING

```
SOURCE: manhwa_chapter.pdf
    │
    ▼
[AGENT 1] PDF Extractor
    → Renders each page as high-res PNG (300 DPI)
    → OCR reads all text bubbles → raw_dialogue.txt
    │
    ▼
[AGENT 2] NVIDIA NIM Script Writer (LLM)
    → Turns fragmented OCR text → cinematic narration script
    → Outputs: final_script.txt
    │
    ▼
[AGENT 3] Voice Generator
    → Primary: Edge-TTS (Microsoft free, 300+ voices, NO API KEY NEEDED)
    → Upgrade: NVIDIA NIM Riva TTS endpoint (if your NIM plan includes it)
    → Outputs: narration.mp3
    │
    ▼
[AGENT 4] Subtitle Generator (Whisper)
    → Transcribes narration.mp3 → subtitles.srt (frame-accurate)
    │
    ▼
[AGENT 5] FFmpeg Video Compiler
    → Panels + narration audio + Ken Burns motion effect + subtitles + bgm
    → Outputs: final_video.mp4 (1920x1080 for long-form OR 1080x1920 for Shorts)
    │
    ▼
OUTPUT: YouTube-ready MP4 in /output/
```

---

## PHASE 1: SCAFFOLD THE PROJECT STRUCTURE

**Instruct OpenCode to create this exact folder layout:**

```
manhwa-factory/
├── input/
│   ├── source.pdf          ← drop manhwa PDF here
│   └── bg_music.mp3        ← background lofi/ambient music
├── workspace/
│   ├── panels/             ← extracted PNG pages
│   ├── ocr_raw.txt         ← raw OCR text dump
│   ├── final_script.txt    ← NIM-generated narration
│   ├── narration.mp3       ← TTS audio output
│   └── subtitles.srt       ← Whisper subtitle file
├── output/
│   └── final_video.mp4     ← compiled YouTube video
├── config/
│   └── settings.json       ← API keys, voice config, NIM model choice
├── agents/
│   ├── agent1_extractor.py
│   ├── agent2_scriptwriter.py
│   ├── agent3_voice.py
│   ├── agent4_subtitles.py
│   └── agent5_compiler.py
├── run_pipeline.py          ← master runner — runs all agents in sequence
└── requirements.txt
```

---

## PHASE 2: INSTALL DEPENDENCIES

**Tell OpenCode to create `requirements.txt` with these:**

```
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

**Then run:**
```bash
pip install -r requirements.txt
```

---

## PHASE 3: CONFIG FILE

**Tell OpenCode to create `config/settings.json`:**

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

> **Voice Options for `edge_tts_voice`**:
> - `en-US-GuyNeural` → deep male, good for action/drama
> - `en-US-JennyNeural` → female, clean and clear
> - `en-GB-RyanNeural` → British male, cinematic feel
> - `en-US-DavisNeural` → dramatic male
>
> **NIM LLM Model Options** (pick what your plan supports):
> - `nvidia/llama-3.1-nemotron-70b-instruct` ← best for creative writing
> - `meta/llama-3.1-70b-instruct`
> - `mistralai/mixtral-8x22b-instruct-v0.1`

---

## PHASE 4: BUILD AGENT 1 — PDF EXTRACTOR

**Tell OpenCode to create `agents/agent1_extractor.py`:**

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
    reader = easyocr.Reader(['en'], gpu=True)  # Set gpu=False if no CUDA
    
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

---

## PHASE 5: BUILD AGENT 2 — NVIDIA NIM SCRIPT WRITER

**Tell OpenCode to create `agents/agent2_scriptwriter.py`:**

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

---

## PHASE 6: BUILD AGENT 3 — VOICE GENERATOR

**Tell OpenCode to create `agents/agent3_voice.py`:**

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

> **NVIDIA NIM TTS UPGRADE NOTE** (for OpenCode):
> If your NIM plan includes `nvidia/fastpitch-hifigan-tts` or Riva TTS endpoint,
> add this alternative function below the edge-tts one:
> ```python
> def run_nim_tts(text, nim_api_key, output_file):
>     # Use NIM Riva TTS REST endpoint
>     # endpoint: https://api.nvcf.nvidia.com/v2/nvcf/pexec/functions/{function_id}
>     # Check your NIM dashboard for your Riva TTS function ID
>     pass
> ```

---

## PHASE 7: BUILD AGENT 4 — SUBTITLE GENERATOR

**Tell OpenCode to create `agents/agent4_subtitles.py`:**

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
    
    # Use "small" for speed or "medium" for accuracy — both run locally
    model = WhisperModel("small", device="cuda", compute_type="float16")
    # If no GPU: WhisperModel("small", device="cpu", compute_type="int8")
    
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

---

## PHASE 8: BUILD AGENT 5 — VIDEO COMPILER (FFmpeg)

**Tell OpenCode to create `agents/agent5_compiler.py`:**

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

---

## PHASE 9: BUILD THE MASTER RUNNER

**Tell OpenCode to create `run_pipeline.py`:**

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

---

## PHASE 10: MAKE AGENTS IMPORTABLE

**Tell OpenCode to create `agents/__init__.py`:**
```python
# Manhwa Factory Agents
```

---

## PHASE 11: HOW TO RUN

```bash
# First time setup
pip install -r requirements.txt

# Run full pipeline on a manhwa PDF
python run_pipeline.py --pdf input/source.pdf

# Skip re-extracting panels (saves time if PDF already processed)
python run_pipeline.py --pdf input/source.pdf --skip-ocr

# Generate YouTube Shorts version (vertical 9:16)
python run_pipeline.py --pdf input/source.pdf --shorts

# Skip script generation (if you've manually edited the script)
python run_pipeline.py --pdf input/source.pdf --skip-script
```

---

## PHASE 12: MONETIZATION SYSTEM

### YouTube Channel Setup
```
Channel Name Ideas:
- "ManhwaVault"
- "PanelDrop"
- "WebtoonNarrated"
- "ManhwaSpeak"

Upload Schedule: 1 video/day (each chapter = 1 video, 8-15 mins)
Niche: Action/Isekai manhwa (highest CPM: $3-8 per 1000 views)
```

### Revenue Streams

| Stream | How | Est. Monthly (at 50k views/mo) |
|--------|-----|-------------------------------|
| YouTube AdSense | Auto, after monetization | ₹15,000 – ₹40,000 |
| Digital Prompt Packs | Sell on Gumroad ($4.99) | ₹5,000 – ₹20,000 |
| AI Script Packs | Fiverr/Gumroad ($9.99) | ₹5,000 – ₹15,000 |
| Channel memberships | After 500 members | ₹3,000 – ₹10,000 |

### Pinterest Automation (Bonus Traffic)
```
After every video:
1. Extract 5-8 key frames from final_video.mp4
2. Create pins with titles like:
   - "Top 10 Overpowered MC Manhwa 2024"
   - "Best Solo Leveling Alternative Manhwa"
3. Link pins to YouTube video
4. Pinterest drives 20-40% extra traffic at zero cost
```

---

## IMPORTANT: NVIDIA NIM USAGE STRATEGY

```
NIM COST OPTIMIZATION:
- Use NIM LLM ONLY for Agent 2 (script writing) — most critical step
- Edge-TTS for voice — completely free, professional quality
- Whisper runs locally — zero cost
- FFmpeg — open source, zero cost

Per video NIM cost:
- ~1500 tokens input + ~1200 tokens output = ~2700 tokens
- At NIM pricing: roughly $0.001 - $0.005 per video
- 100 videos/month = under $0.50 NIM spend
- Revenue potential from 100 videos: ₹15,000+/month

THIS IS HIGH MARGIN. NIM cost is negligible.
```

---

## QUICK TROUBLESHOOTING GUIDE FOR OPENCODE

| Problem | Fix |
|---------|-----|
| EasyOCR fails | Set `gpu=False` in agent1, or install CUDA toolkit |
| FFmpeg not found | `sudo apt install ffmpeg` or `choco install ffmpeg` |
| NIM API 401 error | Check `nim_api_key` in settings.json |
| Video too long | Reduce `max_tokens` in agent2 to 1200 |
| Poor OCR on colored panels | Install `tesseract-ocr` and switch to pytesseract |
| Whisper slow | Switch to `device="cpu"` and `model="tiny"` |
| Ken Burns looks choppy | Increase `output_fps` to 60 in settings.json |

---

## FINAL CHECKLIST BEFORE FIRST RUN

- [ ] NVIDIA NIM API key in `config/settings.json`
- [ ] `ffmpeg` installed and in PATH (`ffmpeg -version` should work)
- [ ] A manhwa PDF placed at `input/source.pdf`
- [ ] A lofi/ambient MP3 at `input/bg_music.mp3` (or skip BGM)
- [ ] GPU available for EasyOCR + Whisper (or set `gpu=False`)
- [ ] Run `python run_pipeline.py --pdf input/source.pdf`
- [ ] Check `output/final_video.mp4`

---

*Built for Pravin | Manhwa Video Factory v1.0 | NVIDIA NIM + Edge-TTS + Whisper + FFmpeg*
