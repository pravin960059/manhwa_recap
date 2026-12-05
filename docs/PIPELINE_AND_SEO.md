# Manhwa Recap Pipeline, Story Extraction & YouTube SEO Playbook

This document captures the complete end-to-end production pipeline, story-extraction architecture, rendering standards, YouTube upload/SEO workflow, and performance-analysis practices used for the **Manhwa Star** channel.

---

## 1. End-to-End Architecture Overview

```text
Source Site (madarascans.net / elftoon.net)
   │  Scrape chapter pages (skip cover/watermark edges)
   ▼
Ingest & Perception (ingest_engine.py, page_triage.py, strip_coverage.py, perception_engine.py)
   │  SHA-256 hash → SeamFinder → Dual panel detection → Subject-safe crops → RapidOCR
   ▼
Story Extraction & Verification (story_first_recap.py, story_engine.py, script_verifier.py)
   │  Watermark/noise cleanup → Locked character genders/aliases → LLM beats (NVIDIA NIM) → Verification
   ▼
Audio Mastering (audio_engine.py)
   │  Edge-TTS (en-US-AndrewNeural, +7%, -2Hz) → silenceremove → acompressor → -14 LUFS loudnorm
   ▼
Visual Rendering & Captions (virtual_camera.py, layout_caption_engine.py, render_engine.py)
   │  1920x1080 @ 30fps Virtual Camera pans/zooms + burned-in karaoke captions + SRT generation
   ▼
Retention Packaging (cta_generator.py)
   │  4-scene uncaptioned Cold Open (0:00–0:18) → Animated Manhwa Star Intro → Mid-Roll CTA → Outro CTA
   ▼
YouTube SEO, Upload & Analytics (youtube_uploader.py, upload_*.py, youtube_analytics.py)
   │  Researched title/tags/chapters → 1280x720 thumbnail → Merged SRT → Playlist → Pinned comment
```

---

## 2. Scraping & Chapter Ingest

1. **Supported Scrapers:**
   - **MadaraScans (`madarascans.net`):** Parses `ts_reader.run(...)` JSON from chapter HTML (`run_married_dragon_25ch.py` / `scrape_madara_chapter_slug`). Empty placeholder chapters are detected and skipped.
   - **ElfToon (`elftoon.net`):** Parses Next.js image paths matching `/uploads/series/<slug>/[^/]+/p\d+.*\.(webp|jpg|jpeg|png)` (`run_rebel_tyrant_noble_20ch.py` / `scrape_elftoon_chapter`), filtering out `cover-*` images.
2. **Storage Layout:** Raw scraped chapters and heavy working directories are stored on `D:\manhwa_recap_work\` (`input/<series>/chapter_<N>/` and `<series>_<N>ch_16x9/`) to avoid filling `C:`. Per-chapter temporary folders (`working_pages`, `panels`, `clips`, `audio`) are cleaned up after each chapter MP4 finishes, keeping only the final `chapter_<N>_story_16x9.mp4` and `captions_16x9.srt`.
3. **Deterministic Ingest & Strip Slicing:**
   - `agents/ingest_engine.py` (`ChapterIngester`) hashes and stores pages in the SQLite registry (`agents/unified_database.py`).
   - `agents/page_triage.py` (`PageTriager`) filters non-story/credits pages.
   - `agents/strip_coverage.py` (`stitch_story_pages`, `slice_strip_with_coverage`) and `agents/perception_engine.py` (`SeamFinder`, `crop_validator.py`) detect whitespace/gutter seams using Sobel edge density and row variance so characters are never split across panel crops.

---

## 3. Story Extraction & Anti-Hallucination Grounding

Implemented in `agents/story_first_recap.py`, `agents/story_engine.py`, and `agents/script_verifier.py`:

1. **Per-Panel OCR & Cleaning:**
   - `extract_panel_ocrs` runs `RapidOCR` on width-normalized panel crops (`<= 560px` wide).
   - `clean_ocr_text` strips scanlation watermarks (`WATERMARK_PATTERNS`: `ASURA SCANS`, `REAPER SCANS`, `MADARA SCANS`, URLs, `DISCORD`, `CHAPTER \d+`, etc.) and short OCR noise.
2. **Story-First LLM Beat Generation (`generate_story_beats_llm`):**
   - Calls NVIDIA NIM (`https://integrate.api.nvidia.com/v1`) with `nvidia/nemotron-3.5-bolt-e4b`.
   - Passes a compact sequential panel digest (`[idx] (wxh): ocr_clean`), locked character dictionary (`known_chars` with `name`, `gender`, `aliases`), `known_relations`, and rolling `prior_summary` (last ~1200 chars of prior chapters) for arc continuity.
   - Returns strict JSON (`{"summary": "...", "beats": [{"panel_idx": ..., "narration": "..."}]}`) aligned sequentially to distinct, non-repeating panels.
3. **Verification & Continuity (`ScriptVerifier` & `StoryGraph`):**
   - Verifies character names, pronoun-to-gender consistency, and relationship constraints before audio synthesis.
   - Tracks time-stamped facts (`subject_id`, `predicate`, `object`, `source_shot_id`) in SQLite (`facts` table) to prevent premature spoilers.
   - **Known Pitfalls to Guard Against:**
     - Crop/blur scanlation watermarks (`ELFTOON.com`, etc.) near top/bottom margins of raw pages.
     - Enforce canonical character names in `known_chars` + `PronunciationLexicon` to prevent OCR name drift across chapters.
     - Strip raw SFX (`uwoooo!`) and untranslated honorifics (`-sama`, `-chan`) before TTS.

---

## 4. Voice Synthesis & Audio Mastering

Implemented in `agents/audio_engine.py` (`AudioSynthesizer`):

- **Voice:** `en-US-AndrewNeural` via Edge-TTS.
- **Pacing:** `DEFAULT_EDGE_RATE = "+7%"`, `DEFAULT_EDGE_PITCH = "-2Hz"`, with `pad_s = 0.14` (`140ms`) inter-beat silence gaps in `build_story_first_chapter_video` (tuned down from `+14%` / `80ms` so narration sounds engaging without feeling rushed).
- **Audio Chain:**
  1. Edge-TTS synthesis (with `PronunciationLexicon` normalization).
  2. `silenceremove` trim to remove dead leading/trailing gaps.
  3. `acompressor` dynamic range leveling.
  4. `loudnorm` targeting **`-14 LUFS`** integrated loudness (`24000 Hz`, mono, `128 kbps` AAC).

---

## 5. Video Rendering, Virtual Camera & Captions

- **Virtual Camera (`agents/virtual_camera.py`):** `render_shot_clip` detects focal/face centers and renders smooth 16:9 (`1920x1080 @ 30fps`) pan/zoom motion matched to each beat's audio duration.
- **Dynamic Captions (`agents/layout_caption_engine.py`):** `build_dynamic_captions` and `place_overlays_safely` burn high-contrast, word-highlighted captions into the lower safe zone (`captions_16x9.srt` is also saved per chapter for later soft-subtitle upload).
- **Final Assembly (`agents/render_engine.py`):** `RenderEngine.assemble_chapter_video` concatenates the cold open, channel intro, chapter clips, mid-roll CTA, and outro CTA into a single `h264`/`aac` `1920x1080 @ 30fps` MP4.

---

## 6. Retention Packaging & Channel Branding

Implemented in `agents/cta_generator.py`:

1. **Dynamic Multi-Scene Cold Open (`build_dynamic_hook_sequence`):**
   - **0:00–~0:18** uses **4 distinct, clean, uncaptioned raw panels** (`overlays=None`, NO top-left chapter badge, NO burned-in captions from later chapters) so viewers never see mismatched double captions in the first 5 seconds.
   - Narration delivers a tight 4-beat plot hook accurate to the story.
2. **Animated Channel Intro (`build_channel_intro_sting`):**
   - Uses `workspace/manhwa_star_avatar_800x800.png`.
   - Renders a **~2.4s `1920x1080 @ 30fps`** animated emblem reveal: deep purple-noir radial glow, ambient logo aura, rotating purple/gold energy arcs, ease-out scale punch-in (`0.76x → 1.05x`), diagonal glossy sheen sweep, and `"STORY-FIRST MANHWA RECAPS"` fade-in.
   - Must cut **directly** into an active Chapter 1 panel (patch/skip any blank grey top-margin frames at `t < 3.25s` in Chapter 1 so there is zero dead screen after the intro).
3. **Mid-Roll & Outro Subscribe CTAs (`build_cta_clip`):**
   - Mid-roll card inserted after Chapter 10 (`ENJOYING THE STORY?` / `SUBSCRIBE & LIKE`).
   - Outro card appended after the final chapter (`TO BE CONTINUED...` / `SUBSCRIBE FOR MORE`), leaving the final 5–10s clean for YouTube Studio End Screens.

---

## 7. Thumbnail Design Rules

- **Format:** `1280x720` JPEG (`< 2 MB`).
- **What Works Best for Manhwa Recaps:**
  - **Authentic Panel Split / Character Close-Up** (preferred over generic AI art): high-contrast emotional/bloodied MC face on the left + dynamic power/aura panel on the right, separated by a sharp glowing diagonal slash.
  - **Text:** Maximum **2–3 bold words** (`STOLEN 7 WINGS`, `TRASH RANK?!`, `BACK IN TIME`) in high-contrast white + yellow/gold with thick black outlines. Never repeat the full title on the thumbnail.
  - **Safe Zones:** Keep the **bottom-right corner completely clear** of text/faces so YouTube's duration badge (`57:10`) never covers it.
  - **Cleanliness:** Crop out any scanlation site logos (`ELFTOON.com`, etc.).

---

## 8. YouTube Upload, SEO & Growth Strategy

Implemented in `youtube_uploader.py` and `upload_*.py`:

1. **Direct Public vs. Scheduled Uploads:**
   - Prefer **direct `privacy="public"` uploads** during peak traffic windows (~**9:00 PM IST / 10:30 AM EST**), or space uploads **48–72 hours apart** so new videos don't cannibalize initial Browse/Suggested test impressions.
   - Avoid deleting and re-uploading the same MP4 repeatedly; give each upload at least 48–72 hours for Browse/Suggested impressions to ramp.
2. **Title Formula (60–100 chars):**
   - Lead with a specific, accurate betrayal/power hook + chapter range (`[1-20]`):
     - e.g. `His Own Father Stole His 7 Wings & Left Him to Die—Now He's Back to Destroy His Clan [1-20]`
   - Include `Manhwa Recap` / series title when targeting Search + Browse together.
3. **Description & Chapters:**
   - First 150 characters must contain the primary keyword/series name and core conflict.
   - Include **6–15 accurate chapter timestamps** starting with `0:00 – Cold Open` and matching exact post-intro cut times.
   - Cross-link the **Full Manhwa Recaps | Binge Watch** playlist (`PLXwCSZmV2tKc`) and top-performing Part 1 videos.
   - Put **5–8 CamelCase hashtags** on the final line only.
4. **Tags (< 500 chars total):**
   - Mix 1 exact series title, 3–4 broad terms (`manhwa recap`, `regression manhwa recap`, `revenge manhwa recap`), 5–6 long-tail phrases, and branded tag (`manhwa star`).
5. **Soft Subtitles (`.srt`):**
   - Merge cold-open cues (starting at `00:00:00,000`) + chapter `captions_16x9.srt` files offset by exact `ffprobe` clip durations (`build_captions()`), and upload via `youtube_uploader.upload_caption`.
6. **Shorts Funnel & Engagement:**
   - Render a punchy 45–50s `1080x1920` vertical Short (`make_short_*.py`) 3–6 hours *after* the long-form upload and link its **Related Video** in YouTube Studio directly to the full recap.
   - Post & pin an ending-specific question in the comments (`commentThreads.insert`) and add a **5–10s End Screen** (`Best for viewer` or `PLXwCSZmV2tKc` + `Subscribe`) in YouTube Studio.

---

## 9. Analytics & Diagnosis Checklist

When a video underperforms in its first 24–72 hours, inspect:
1. **Impressions vs. CTR % (YouTube Studio → Reach):**
   - Low Impressions (`< 100` in first few hours) → video is still waiting for Browse testing (especially if `< 24h` old or uploaded off-peak).
   - High Impressions + **CTR `< 4%`** → swap thumbnail and/or title hook.
2. **First 30-Second Retention (YouTube Studio → Engagement):**
   - Sharp drop at `0:00–0:20` → check for mismatched captions, slow/generic hook, or dead grey/black frames right after the intro bumper.
3. **Early Engagement Velocity:**
   - Videos with early likes and pinned-comment replies (`g7C5jJ9hDew`, `Tkiov3BYNyc`) sustain Browse impressions significantly longer than `0`-like uploads.
4. **OAuth Token Note:**
   - In Google Cloud Testing mode, `token.json` expires every 7 days (`invalid_grant`). Delete `token.json` and run `youtube_uploader.authenticate_youtube()` to refresh browser OAuth.

- **Automated Pre-Upload QA (`agents/qa_gate.py`):** `run_qa_gate` verifies `1920x1080`, `48kHz` stereo audio (when using `master_voice_with_ducked_bgm`), `1280x720` `< 2MB` thumbnail, zero dead/grey frames in the first 30s (`detect_intro_dead_frames`), zero silences `> 1.8s` (`detect_long_silences`), clean `00:00:00` `.srt` quality (`check_srt_quality`), and `validate_upload_metadata`.
- **Central Channel Config (`config/channel_config.json`):** Stores `binge_playlist_id`, `default_privacy="unlisted"`, `caption_mode="soft_srt"`, title/tag/hashtag limits, and `verify_oauth_before_render()` in `youtube_uploader.py`.
- **Visual Ingest Guards:** `is_blank_or_margin_panel` in `agents/strip_coverage.py` drops empty grey/white transition strips at slice time, and `clean_visual_watermarks` in `agents/page_triage.py` crops/Telea-inpaints scanlation domain banners.
- **High-Res OCR & Blocking Script Gate:** `OCR_MAX_WIDTH = 1120` + CLAHE contrast preprocessing in `agents/story_first_recap.py`, paired with `sanitize_and_verify_chapter` in `agents/script_verifier.py` (normalizing aliases, stripping honorifics/SFX/chapter seams, and catching gender-title contradictions).
- **Audio & Non-Blocking Mid-Roll:** `DEFAULT_EDGE_RATE = "+6%"`, `DEFAULT_EDGE_PITCH = "+0Hz"`, `master_voice_with_ducked_bgm` (`48kHz` stereo AAC `-14 LUFS` with sidechain-ducked BGM) in `agents/audio_engine.py`, and `overlay_nonblocking_midroll` in `agents/cta_generator.py`.

---

## 10. Verification

- Run the automated test suite after any pipeline edit (includes `tests/test_pipeline_fixes.py`):
  ```powershell
  & "C:\Users\pravi\AppData\Local\Programs\Python\Python312\python.exe" -m pytest tests/
  ```
- Verify every rendered MP4 before upload with `ffprobe`:
  ```powershell
  ffprobe -v error -show_entries format=duration,size -show_entries stream=width,height,r_frame_rate,codec_name -of json <video.mp4>
  ```
