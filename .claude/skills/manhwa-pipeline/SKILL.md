---
name: manhwa-pipeline
description: End-to-End Orchestration for Manhwa Video generation
---

# Manhwa Pipeline Skill

This skill provides guidelines and commands for running the fully automated manhwa chapter-to-video pipeline.

## Overview
The pipeline consists of 5 Agents and 1 Orchestrator:
1. **Agent 0 (Scraper)**: Downloads panels from manhwa reader sites.
2. **Agent 1 (Extractor)**: Uses EasyOCR / VLM to extract text and bounding boxes.
3. **Agent 2 (Scriptwriter)**: Uses `nvidia/nemotron-3-ultra-550b-a55b` to write 15+ min expansive, YouTuber-style narrative scripts.
4. **Agent 3 & 4 (Audio/Subtitles)**: Generates TTS via Edge-TTS and subtitles via faster-whisper.
5. **Agent 5 (Compiler)**: Uses FFmpeg NVENC to stitch video, audio, and zoompan effects (smart framing via `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`).

## Memory System
Character memory is stored in `workspace/projects/<project>/memory.json`. 
It tracks:
- Proper names and designations (e.g. Commander Arthur).
- Personality and roles.
- Continuous plot summary and cliffhangers.

## Commands

**Run Single Chapter:**
```bash
python agents/orchestrator.py --url "<START_URL>" --project "<PROJECT_NAME>"
```

**Run Batch (up to N chapters):**
```bash
python agents/batch_orchestrator.py --url "<START_URL>" --project "<PROJECT_NAME>" --max-chapters <N>
```

## Evolving Knowledge
- Whenever encountering out-of-sync audio, DO NOT edit `agent5_compiler.py` static durations. The duration is now dynamically generated via proportional word counts from `final_script.txt`.
- For any VLM timeout issues, ensure `nim_vlm_model` fallback is set properly in `config/settings.json`.
