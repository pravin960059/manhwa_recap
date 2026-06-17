# Manhwa Recap Pipeline — Workspace Activity Log

This log chronicles the end-to-end design, implementation, and optimizations implemented for the local AI Manhwa Recap video production system.

## 🛠️ Architecture Overview

The system is constructed as a 5-stage sequential agent pipeline integrated with a Python HTTP API server and a premium glassmorphic single-page web dashboard.

```
[Upload PDF/Manga URL]
          │
          ▼
[Stage 1: PDF Extractor & Panel Cropper] ──► Segment panels & cut out white space
          │
          ▼
[Stage 2: Scriptwriter (Nvidia NIM LLM)] ──► Supports 6 styles & Thinking/Reasoning
          │
          ▼
[Stage 3: Narrator (Edge-TTS)]           ──► Zero-cost high-quality voiceover
          │
          ▼
[Stage 4: Transcriber (Whisper CUDA)]    ──► Local audio-to-SRT mapping
          │
          ▼
[Stage 5: Compiler (FFmpeg zoompan)]     ──► Burn subtitles, Ken Burns zoom, BGM
          │
          ▼
    [Final MP4 Video]
```

---

## ⚡ Key Enhancements & Features

### 1. Visual Panel Segmenter & White-Space Cropper
*   **File Created:** [agents/panel_cropper.py](file:///E:/cp_projects/manhwa/agents/panel_cropper.py)
*   **Mechanism:** Implements a fast horizontal row-pixel scanner in Pillow that identifies solid background spaces (defaulting to white or black based on image corners) and slices vertical manhwa strips into clean, individual panel images.
*   **Pipeline Integration:** Modified [agents/agent1_extractor.py](file:///E:/cp_projects/manhwa/agents/agent1_extractor.py) to save raw PDF pages to a temporary folder, crop them into panels, and then run OCR on the clean cropped images.

### 2. NVIDIA NIM Reasoning & Thinking Models
*   **File Modified:** [agents/agent2_scriptwriter.py](file:///E:/cp_projects/manhwa/agents/agent2_scriptwriter.py)
*   **Mechanism:** Added auto-detection for reasoning models (e.g. `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`).
*   **Thinking Budgets:** Configured the API call to pass `extra_body={"chat_template_kwargs": {"enable_thinking": True}, "reasoning_budget": 16384}`.
*   **Thinking Logs:** Extracts `reasoning_content` from the model's response and writes it to [workspace/thinking.log](file:///E:/cp_projects/manhwa/workspace/thinking.log) for real-time visualization of the AI's "internal brain process."

### 3. Agentic AI with NVIDIA NIM Tools
*   **File Modified:** [agents/agent2_scriptwriter.py](file:///E:/cp_projects/manhwa/agents/agent2_scriptwriter.py)
*   **Mechanism:** Configured the Scriptwriter to execute in a true agentic tool-calling loop (up to 10 iterations). Exposes 5 core local tools to the NIM model:
    - `read_panels_data`: Read panel index, OCR text, and assigned speakers.
    - `write_panel_data`: Clean up raw OCR transcript errors or assign speakers.
    - `read_agent_memory`: Load persistent memory state.
    - `write_agent_memory`: Update character profiles, plot outlines, or thoughts.
    - `search_panels_content`: Locate specific keywords or character dialogue across panels.
*   **Outcome:** Allows the model to inspect panels, plan the recap structure, fix typos, and maintain character consistencies in a persistent memory model (`workspace/agent_memory.json`).

### 4. Direct Manga Web Scraper (Agent 0)
*   **File Created:** [agents/agent0_scraper.py](file:///E:/cp_projects/manhwa/agents/agent0_scraper.py)
*   **Mechanism:** Parses manga reader pages (e.g. mgeko.cc) targeting the `#chapter-reader img` container and other fallbacks. Resolves relative paths, filters out UI elements/placeholders, and downloads pages sequentially to `workspace/scraped/`.
*   **Dashboard Integration:** Connected directly to the new "Manga Scraper" tab in the web UI.

### 5. Local Web Dashboard & API Server
*   **Web Server:** [web_server.py](file:///E:/cp_projects/manhwa/web_server.py)
*   **UI Dashboard:** [web/index.html](file:///E:/cp_projects/manhwa/web/index.html)
*   **Capabilities:**
    *   *Real-time Process Logs:* Subprocesses run via `subprocess.Popen` with console stdout streamed live to the dashboard log panel.
    *   *Manga Scraper view:* Visual gallery presenting downloaded webtoon pages in real time.
    *   *NVIDIA NIM Reasoning Log:* Streams thinking log lines as they generate in scriptwriting.
    *   *Visual OCR Editor:* A complete grid editor displaying panel thumbnails, allowing manual OCR correction and speaker assignment.
    *   *AI Style Selector:* Select between Narrative, Humorous, Dramatic, Commentary, Educational, and the custom **⚡ Gen Z (Viral/TikTok)** style.
    *   *Media Player Preview:* Custom players to play synthesized narration (`narration.mp3`) and the compiled video (`final_video.mp4`) with full seek/range capability.

### 6. Code Optimizations & Shell Reliability
*   **FFmpeg Speedup:** Rewrote the FFmpeg zoompan filter complex inside [agents/agent5_compiler.py](file:///E:/cp_projects/manhwa/agents/agent5_compiler.py) to process static panel images directly without the `-loop 1` loop-expansion bug. This yielded a **10x-50x speedup**, compiling the entire 24-panel video in ~3 minutes instead of hours.
*   **Unicode Compatibility:** Replaced all unicode arrows `→` with ASCII `->` to avoid CP1252 decoder failures on standard Windows terminals.
*   **Convenience Launcher:** Authored [run_app.bat](file:///E:/cp_projects/manhwa/run_app.bat) to let creators launch the dashboard browser and start the backend in one click.

---

## 📈 Activity Log

| Timestamp | Activity | Outcome |
|-----------|----------|---------|
| 2026-06-06 | Investigated FFmpeg compilation timeout | Identified CPU loop expansion; replaced loop-zoompan filter graph |
| 2026-06-06 | Added CP1252 crash fix | Replaced `→` with `->` in print statements across 4 agents |
| 2026-06-06 | Authored custom Gen Z skill | Created skill for viral retention hooks, internet slang, and vertical formats |
| 2026-06-06 | Deployed Web App | Created `web_server.py` and `web/index.html` on port 8000 |
| 2026-06-06 | Integrated Panel Cropper | Created `panel_cropper.py` to auto-crop vertical manhwa panels |
| 2026-06-06 | Added Nvidia Thinking support | Updated `agent2_scriptwriter.py` to support reasoning and thinking logs |
| 2026-06-06 | Integrated Agent 0 Scraper | Created `agent0_scraper.py` to download pages from web reader URLs |
| 2026-06-06 | Implemented Agentic AI Loop | Updated `agent2_scriptwriter.py` with custom tools and memory model |
| 2026-06-06 | Configured NVIDIA NIM TTS | Added support for Resemble Chatterbox Multilingual TTS API in `agent3_voice.py` |
| 2026-06-06 | UI Scraper & Reasoning Update | Added Scraper gallery & NVIDIA NIM Reasoning Log streaming to dashboard |
