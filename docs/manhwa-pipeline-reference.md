# Manhwa Pipeline & Model Reference

> Comprehensive documentation of the autonomous Manhwa chapter-to-video pipeline, covering all agents, NVIDIA NIM model usage, LangChain integration, and project state.

---

## 1. Pipeline Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                  MANHWA VIDEO GENERATION PIPELINE                │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  Agent 0 ──► Agent 1 ──► Agent 2 ──► Agent 3+4 ──► Agent 5 ──► │
│  Scraper    Extractor    Script      Audio &      Compiler      │
│  (URL/PDF)  (OCR+VLM)    writer      Subtitles    (FFmpeg)      │
│                           │                                      │
│                           └──► Agent 6                           │
│                               Thumbnail                          │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### 1.1 Execution Flow

| Step | Agent | File | Input | Output |
|------|-------|------|-------|--------|
| 0 | Scraper | `agent0_scraper.py` | URL/PDF | scraped panel images |
| 1 | Extractor | `agent1_extractor.py` | scraped images | `ocr_raw.json` (OCR + VLM) |
| 2 | Scriptwriter | `agent2_scriptwriter.py` | `ocr_raw.json` + memory | `final_script.json` + `.txt` |
| 3 | Voice | `agent3_voice.py` | script JSON | per-panel WAV files |
| 4 | Subtitles | `agent4_subtitles.py` | voice WAVs | `.ass` subtitle file |
| 5 | Compiler | `agent5_compiler.py` | panels + audio + subs | final MP4 video |
| 6 | Thumbnail | `agent6_thumbnail.py` | ocr + script JSON | thumbnail PNG |

### 1.2 Orchestrator

**File**: `agents/orchestrator.py`

Runs the full pipeline sequentially for one or more chapters:
```bash
python agents/orchestrator.py --url "<START_URL>" --project "Infinite Mage"
```

---

## 2. NVIDIA NIM Model Usage

All NIM calls use the OpenAI-compatible API via `openai` SDK or LangChain's `ChatNVIDIA`.

### 2.1 Image → Text (VLM)

**Used by**: Agent 1 (Extractor) — `agent1_extractor.py:225`

```python
client = OpenAI(base_url="https://integrate.api.nvidia.com/v1", api_key=...)
response = client.chat.completions.create(
    model="meta/llama-3.2-11b-vision-instruct",
    messages=[{
        "role": "user",
        "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64}"}}
        ]
    }],
    max_tokens=512,
    temperature=0.2
)
```

**Purpose**: Generate per-panel visual descriptions, emotion intensity, character identification, and panel type classification.

**Config keys**: `nim_vlm_model` (default: `meta/llama-3.2-11b-vision-instruct`), `nim_base_url`

### 2.2 Script Writer (LLM)

**Used by**: Agent 2 (Scriptwriter) — `agent2_scriptwriter.py:56`

```python
client = OpenAI(base_url="https://integrate.api.nvidia.com/v1", api_key=...)
response = client.chat.completions.create(
    model="meta/llama-3.3-70b-instruct",
    messages=[...],
    max_tokens=4096
)
```

**Purpose**: Takes OCR text + VLM descriptions + character memory context; generates a structured script JSON with narration, dialogue, emotion tags, and cliffhanger summary.

**Config keys**: `nim_llm_model` (default: `meta/llama-3.3-70b-instruct`), `nim_base_url`

### 2.3 SEO Metadata (LangChain)

**Used by**: `batch_processor.py:140`

```python
from langchain_nvidia_ai_endpoints import ChatNVIDIA
from langchain_core.messages import SystemMessage, HumanMessage

llm = ChatNVIDIA(
    model="nvidia/llama-3.3-nemotron-super-49b-v1.5",
    temperature=0.7,
    top_p=0.95
)
response = llm.invoke([
    SystemMessage(content="Generate YouTube SEO metadata..."),
    HumanMessage(content=all_scripts_text)
])
```

**Purpose**: Generates YouTube title, description, and tags from the final script text. This is the **only LangChain usage** in the project.

**API**: `langchain_nvidia_ai_endpoints.ChatNVIDIA` (NVIDIA AI Endpoints integration)

### 2.4 API Key Resolution

**File**: `agents/common.py:40`

```python
def get_api_key(config=None):
    return (
        os.environ.get("NIM_API_KEY") or
        os.environ.get("NVIDIA_API_KEY") or
        config.get("nim_api_key")       # null in settings.json
    )
```

**Precedence**: Environment variable > `settings.json`

**`.env` file**: Loaded via `dotenv.load_dotenv()` at `common.py` module level (line 8), and also in `batch_processor.py:124`.

---

## 3. LLM/ML Model Registry

| Model | Provider | Used By | Framework | Type |
|-------|----------|---------|-----------|------|
| `meta/llama-3.2-11b-vision-instruct` | NVIDIA NIM | Agent 1 | `openai` SDK | VLM |
| `meta/llama-3.3-70b-instruct` | NVIDIA NIM | Agent 2 | `openai` SDK | LLM |
| `nvidia/llama-3.3-nemotron-super-49b-v1.5` | NVIDIA NIM | `batch_processor.py` | `langchain-nvidia-ai-endpoints` | LLM (SEO) |
| EasyOCR (craft + recognition) | Local | Agent 1 | `easyocr` | OCR |
| Kokoro ONNX TTS | Local (onnxruntime) | Agent 3 | `kokoro-onnx` | TTS |
| `guillaumekln/faster-whisper` (tiny) | Local | Agent 4 | `faster-whisper` | ASR |
| Edge-TTS (Azure TTS) | Cloud (Azure) | Config | `edge-tts` | TTS |
| YOLOv8 (`ogkalu/comic-segment-yolov8m`) | HuggingFace Hub | Agent 1 | `ultralytics` | Panel Detection |
| OpenCV Haar Cascade | OpenCV | Agent 5 | `cv2` | Face Detection |
| PaddleOCR (removed/legacy) | Local | orphaned `paddle_service.py` | PaddlePaddle | OCR |

### 3.1 OCR Engine History

| Engine | Status | Reason |
|--------|--------|--------|
| **PaddleOCR** | ❌ Removed | Repeated DLL conflicts (`shm.dll`), PaddlePaddle 2.6.2 API mismatch, oneDNN bug on CPU |
| **EasyOCR (subprocess)** | ✅ Current | Working via separate subprocess. Thread pool safety issues resolved with per-worker timeout. |

Current OCR implementation: `agents/easyocr_service.py` — separate subprocess communicating via stdin/stdout JSON protocol.

### 3.2 TTS Engine

| Engine | Status | Notes |
|--------|--------|-------|
| **Kokoro (ONNX)** | ✅ Primary | Local, fast, multiple voice profiles. Models at `workspace/models/kokoro/` |
| **Edge-TTS** | 🔁 Fallback | Configured in `settings.json` as alternative |

---

## 4. Per-Agent Architecture Details

### Agent 0: Scraper (`agent0_scraper.py`)

- **Input**: Manhwa reader URL or PDF file path
- **Process**: BeautifulSoup + requests for URLs, PyMuPDF (`fitz`) for PDFs
- **Output**: Directory of JPEG page images in `workspace/projects/<title>/chapter_N/scraped/`

### Agent 1: Extractor (`agent1_extractor.py`)

- **Stage 1 — Panel Detection**: OpenCV contour analysis → YOLOv8 fallback → raw slicing
- **Stage 2 — OCR**: EasyOCR subprocess (JSON protocol via stdin/stdout)
- **Stage 3 — VLM**: NVIDIA NIM `llama-3.2-11b-vision-instruct` via OpenAI SDK
- **Concurrency**: `ThreadPoolExecutor(max_workers=N)` with `RateLimiter` (35 req/min for VLM)
- **Output**: `ocr_raw.json` — 138 panels with per-panel OCR text + VLM descriptions + emotion/type metadata

### Agent 2: Scriptwriter (`agent2_scriptwriter.py`)

- **Input**: `ocr_raw.json` + `memory.json` (character profiles, plot threads, cliffhangers)
- **Process**: Chunks panels (30 per chunk), calls NIM LLM for each chunk, merges results
- **Memory System**: `agents/memory.py` — `memory.json` stores series title, character catalog, location catalog, plot threads, emotion arcs, chapter endings
- **Output**: `final_script.json` (structured per-panel narration) + `final_script.txt` (plain text prose)

### Agent 3: Voice (`agent3_voice.py`)

- **Engine**: Kokoro ONNX TTS
- **Emotion Mapping**: 6 voice profiles (INTENSE → af_heart, WHISPER → af_bella, etc.)
- **Post-processing**: Normalize to -14 LUFS (via pydub)
- **Output**: Per-panel WAV files in `workspace/projects/<title>/chapter_N/audio/`

### Agent 4: Subtitles (`agent4_subtitles.py`)

- **Engine**: `faster-whisper` (tiny model) for alignment
- **Format**: Advanced SubStation Alpha (`.ass`) with styled per-emotion styles
- **Styles**: Default, Intense, Whisper, Dramatic — configured in `.ass` header
- **Output**: `subtitles.ass` + per-panel SRT files

### Agent 5: Compiler (`agent5_compiler.py`)

- **Video**: moviepy + FFmpeg (NVENC for GPU encoding)
- **Effects**: Ken Burns (face-detection-aware pan/zoom), 3-track audio mixing (voice + music + no SFX), LUT color grading placeholders
- **Focal Point**: OpenCV Haar Cascade face detection → randomize zoom direction
- **Output**: `final_video.mp4`

### Agent 6: Thumbnail (`agent6_thumbnail.py`)

- **Selection**: Picks panel with highest `emotion_intensity + is_key_moment` score
- **Post-processing**: Contrast/saturation boost (PIL `ImageEnhance`)
- **Text Overlay**: Large bold title + chapter number using PIL `ImageFont`
- **Output**: `thumbnail.png`

---

## 5. Configuration Reference

**File**: `config/settings.json`

```json
{
  "nim_api_key": null,                    // Set via env var NIM_API_KEY
  "nim_base_url": "https://integrate.api.nvidia.com/v1",
  "nim_vlm_model": "meta/llama-3.2-11b-vision-instruct",
  "nim_llm_model": "meta/llama-3.3-70b-instruct",
  "nim_llm_model_fallback": "nvidia/nemotron-4-340b-instruct",
  "ocr_engine": "easyocr",
  "pdf_dpi": 150,
  "tts_engine": "edge-tts",
  "nim_tts_model": "nvidia/parakeet-tts-1.1b",
  "edge_tts_voice": "en-US-GuyNeural",
  "video_format": "landscape",
  "video_resolution": "1920x1080",
  "ken_burns_zoom_rate": 0.0004,
  "output_fps": 30,
  "active_project": "Infinite Mage",
  "active_chapter": 1,
  "max_vlm_workers": 4,
  "max_clip_workers": 2
}
```

---

## 6. Project State (as of June 16, 2026)

### Infinite Mage — Chapter 1

| Stage | Status | Details |
|-------|--------|---------|
| Scrape (Agent 0) | ✅ Done | 20 pages downloaded |
| Extract (Agent 1) | ✅ Done (partial) | 138 panels detected, VLM descriptions all working, OCR text still empty due to EasyOCR subprocess I/O timeout on Windows |
| Script (Agent 2) | ❌ Blocked | Needs valid `ocr_raw.json` with OCR text |
| Voice (Agent 3) | ⏳ Not yet | — |
| Subtitles (Agent 4) | ⏳ Not yet | — |
| Compile (Agent 5) | ⏳ Not yet | — |
| Thumbnail (Agent 6) | ⏳ Not yet | — |

### Current Bugs

1. **OCR subprocess timeout on Windows** — `select.select` doesn't work on Windows pipes. Fixed with thread-based timeout but needs verification.
2. **YOLOv8 model not found** — `ogkalu/comic-segment-yolov8m` not available. Falls back to raw image slicing.
3. **VLM 404 on first calls** — Model needs initial warm-up. After first successful call it works consistently.

---

## 7. Key File Map

| File | Purpose |
|------|---------|
| `agents/orchestrator.py` | Full pipeline orchestrator |
| `agents/agent0_scraper.py` | Web/PDF scraper |
| `agents/agent1_extractor.py` | Panel detection + OCR + VLM |
| `agents/easyocr_service.py` | EasyOCR subprocess worker |
| `agents/agent2_scriptwriter.py` | NIM LLM script generation |
| `agents/agent3_voice.py` | Kokoro ONNX TTS |
| `agents/agent4_subtitles.py` | Whisper alignment + .ass subtitles |
| `agents/agent5_compiler.py` | FFmpeg video compilation |
| `agents/agent6_thumbnail.py` | Thumbnail generation |
| `agents/memory.py` | Persistent character/chapter memory |
| `agents/common.py` | Config loading, API key resolution |
| `agents/orchestrator.py` | Sequential pipeline runner |
| `batch_processor.py` | SEO metadata (LangChain) |

---

## 8. Requirements Dependencies (pip)

| Library | Purpose |
|---------|---------|
| `easyocr` | OCR engine |
| `openai` | NVIDIA NIM API client (VLM, LLM) |
| `langchain-nvidia-ai-endpoints` | LangChain NVIDIA integration (SEO) |
| `langchain-core` | LangChain messages/chain (SEO) |
| `ultralytics` | YOLOv8 panel detection |
| `kokoro-onnx` | Local TTS |
| `faster-whisper` | ASR/subtitle alignment |
| `moviepy` | Video compilation |
| `opencv-python` | Image processing, face detection |
| `Pillow` | Image manipulation |
| `pydub` | Audio normalization |
| `pyMuPDF` | PDF processing |
| `beautifulsoup4` | Web scraping |
| `python-dotenv` | Environment variable loading |
| `numpy` | Numeric processing |
| `tqdm` | Progress bars |
| `edge-tts` | Fallback TTS |
| `soundfile` | Audio file I/O |
