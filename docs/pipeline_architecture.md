# Autonomous Manhwa Recap Pipeline Architecture

## 1. Project Goal
To create a fully autonomous, high-retention pipeline that converts raw Manhwa chapters (from web URLs or PDFs) into engaging, YouTube-ready video recaps. 
The system is optimized to generate **5-7 minute videos** per chapter with high-fidelity pacing, engaging scriptwriting, dynamic visual effects (Ken Burns), and seamless continuity between episodes without manual human intervention.

---

## 2. Architecture Overview & Agent Flow

The system uses a sequential, multi-agent microservice architecture orchestrated by `agents/orchestrator.py`.

### Agent 0: Scraper (`agent0_scraper.py`)
- **Purpose**: Downloads images from supported web reader URLs (e.g., AsuraScans).
- **Tech Stack**: `requests`, `BeautifulSoup`, browser masquerading.

### Agent 1: Extractor (`agent1_extractor.py`)
- **Purpose**: Crops vertical strips into individual panels, extracts dialogue, and describes the scene.
- **Latest Implementation**: 
  - Uses `EasyOCR` (GPU accelerated) for text extraction.
  - Uses **NVIDIA NIM Vision Language Models** (e.g., Llama 3.2 Vision) to generate a "Visual Description" of what is physically happening in the panel.
  - Runs in **Parallel (Multi-threading)** using a `ThreadPoolExecutor` and a thread-safe `RateLimiter` to maximize speed while avoiding 429 Too Many Requests errors.
  - Pre-filters promotional noise and watermark text.

### Agent 2: Scriptwriter (`agent2_scriptwriter.py`)
- **Purpose**: Transforms raw OCR text and visual descriptions into a dramatic narration script.
- **Latest Implementation**: 
  - Uses **NVIDIA NIM LLMs** (e.g., Llama 3.3 Nemotron Super 49B) via function calling for structured JSON output.
  - Explicitly targets a concise **5-7 minute duration (~600-900 words)** by utilizing a `skip=true` flag for transitional/unimportant panels.
  - Injects global plot memory and character behavior to prevent AI hallucinations.

### Agent 3: Voice Generation (`agent3_voice.py`)
- **Purpose**: Generates high-quality narration audio.
- **Tech Stack**: `edge-tts` (Primary), fallback to NVIDIA NIM TTS or Resemble API.

### Agent 4: Subtitles (`agent4_subtitles.py`)
- **Purpose**: Aligns voice generation with text to create `.srt` files.
- **Tech Stack**: Word-boundary offset calculations.

### Agent 5: Video Compiler (`agent5_compiler.py`)
- **Purpose**: Renders the final `final_video.mp4`.
- **Latest Implementation**: 
  - **FFmpeg** powered single-pass encoding (NVENC hardware acceleration when available).
  - Calculates dynamic screen time based on script word count. Unmentioned/skipped panels get flashed briefly.
  - **Focal Logic**: Uses `focal.py` (gradient saliency biased to the top 25% of the panel) to execute smart Ken Burns zoom/pan effects that keep character heads/faces perfectly in frame.
  - Applies genre-specific color grading.

### Memory & Continuity Module (`memory.py`)
- **Purpose**: Acts as the "brain" across multiple chapters.
- **Latest Implementation**: 
  - Stores detailed character bios (behavior, speech patterns) and the overarching global synopsis.
  - Captures the exact ending cliffhanger/summary of Chapter N and feeds it into the prompt for Chapter N+1 to ensure seamless story continuity without repeating recaps.

---

## 3. Technology Stack & Frameworks
- **Language**: Python 3.10+
- **Video Processing**: FFmpeg, PIL (Pillow), NumPy
- **OCR Engine**: EasyOCR (PyTorch/CUDA)
- **AI/LLM Endpoints**: NVIDIA NIM APIs (OpenAI-compatible client)
- **Audio Generation**: Edge-TTS
- **Concurrency**: `concurrent.futures.ThreadPoolExecutor`, `threading.Lock`

---

## 4. Pipeline Execution Flow
1. User provides a Manhwa URL to `orchestrator.py`.
2. Images are downloaded to `workspace/projects/<name>/chapter_X/scraped`.
3. `agent1_extractor.py` crops panels and builds `ocr_raw.txt` containing `[PANEL 1] Dialogue: ... | Visual Description: ...`
4. `memory.py` injects character context.
5. `agent2_scriptwriter.py` reads `ocr_raw.txt` and outputs `final_script.json` & `final_script.txt`.
6. Audio and Subtitles are generated from the script.
7. `agent5_compiler.py` composites the panels, audio, subtitles, and music cues into `final_video.mp4`.
8. *[Deprecated/Removed]*: `agent6_verifier.py` (The "Recovered" Step) has been bypassed to heavily reduce generation times.

---

## 5. Next Planned Evolutions (Current Roadmap)
1. Bypassing the Verifier (`agent6`) to speed up end-to-end execution.
2. Dialing in the `agent2` prompt for exact 5-7 min word counts.
3. Updating the top-biased focal point logic to eliminate "headless" panning.
4. Seamless chapter-to-chapter transitions enforcing strict progression logic.
