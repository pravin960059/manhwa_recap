# Autonomous Manhwa Recap Pipeline Architecture — v2.0

## 1. Project Goal

To create a fully autonomous, high-retention pipeline that converts raw Manhwa chapters
(from web URLs or PDFs) into **cinematic, YouTube-ready video recaps** comparable to
market-quality productions.

The system targets:
- **5–7 minute videos** per chapter
- Dynamic audio layering (voice + background music + SFX)
- Cinematic panel transitions and intelligent Ken Burns effects
- Emotional prosody in narration voice
- Deep, structured memory across all chapters for consistent continuity

---

## 2. What Was Wrong With v1 & What v2 Fixes

| v1 Flaw | Root Cause | v2 Fix |
|---|---|---|
| Naive "vertical strip" panel cropping | Assumed webtoon-only layout | YOLOv8 panel detector + OpenCV contour analysis |
| EasyOCR poor accuracy on manhwa fonts | Not trained on stylized comic fonts | PaddleOCR (superior comic OCR, free) |
| Flat, emotionless narration voice | Edge-TTS default with no prosody | Kokoro-82M TTS + per-segment SSML prosody tags |
| No music or sound effects | Not in pipeline | Dynamic music cue system + SFX layer in Agent 5 |
| Hard cuts only between panels | No transition logic | Scene-type-aware transitions (crossfade / flash / wipe) |
| No intro hook or outro teaser | Script had no structure enforcement | Scriptwriter enforces Hook → Body → Cliffhanger Outro |
| Memory: only bios + synopsis | Shallow schema | Full scene graph, emotion arc, plot threads, character catalog |
| No thumbnail | Not in pipeline | Agent 6: Thumbnail Generator |
| PDF input missing | Agent 0 URL-only | Agent 0 handles both URL and PDF via PyMuPDF |
| No quality gate (agent6 removed) | Removed for speed | Lightweight inline validation at each agent boundary |
| No character name cards or title cards | Not in compiler | Agent 5 generates chapter title card + character lower-thirds |
| Single-track audio | No audio mixer | Three-track mix: Voice + Music + SFX with ducking |
| Color grading too broad (genre-only) | No per-panel mood data | Per-panel LUT applied by emotion_type from Agent 1 |

---

## 3. Architecture Overview & Agent Flow

Orchestrated by `agents/orchestrator.py`.
All agents share the workspace at `workspace/projects/<series_name>/chapter_X/`.

```
orchestrator.py
│
├── agent0_scraper.py        → scraped_images/ + chapter_meta.json
├── agent1_extractor.py      → ocr_raw.json (structured, per-panel)
│   └── memory.get_character_catalog()
├── agent2_scriptwriter.py   → final_script.json + final_script.txt
│   └── memory.get_context_for_chapter()
├── agent3_voice.py          → narration.wav (prosody-injected)
├── agent4_subtitles.py      → subtitles.ass (styled)
├── agent5_compiler.py       → final_video.mp4
│   ├── music/ (auto-selected by music_cue)
│   └── sfx/  (triggered by sfx_cue per panel)
├── agent6_thumbnail.py      → thumbnail.png (1280×720)
└── memory.update_chapter()  → memory.json updated for next chapter
```

---

## 4. Agent Specifications

---

### Agent 0: Scraper & Ingestor (`agent0_scraper.py`)

**Purpose**: Acquires chapter images from web URLs or PDF files and extracts chapter metadata.

**v2 Changes:**
- **Dual-mode input**: `--source url` or `--source pdf`
- **PDF mode**: Uses `PyMuPDF (fitz)` to render each page at 300 DPI as PNG
- **URL mode**: Exponential backoff + retry (max 5 retries), randomized User-Agent rotation
  via `fake-useragent`, 1.5–3s randomized request delay
- Extracts and saves `chapter_meta.json`:
  ```json
  {
    "series_name": "Solo Leveling",
    "chapter_number": 14,
    "chapter_title": "The Weakest Hunter",
    "source_type": "url",
    "page_count": 48,
    "scraped_at": "2025-06-12T10:30:00"
  }
  ```

**Tech Stack**: `requests`, `BeautifulSoup`, `PyMuPDF (fitz)`, `fake-useragent`

---

### Agent 1: Panel Extractor (`agent1_extractor.py`) — Major Rewrite

**Purpose**: Detects panels, extracts and classifies text, generates visual + emotional descriptions.

---

#### 1.1 Panel Detection (Replaces Vertical Strip Cropping)

Two-stage detection:

**Stage 1 — Contour Analysis (fast, free):**
- Convert page to grayscale → threshold → `cv2.findContours`
- Filter contours by minimum area (discard gutters and margins)
- Sort detected panels by reading order: top-to-bottom, then left-to-right within rows

**Stage 2 — YOLOv8 Comic Panel Detector (fallback for complex layouts):**
- Used when contour count is 0 or 1 (splash page or failed detection)
- Weights: `manga-panel-extractor` (free, HuggingFace: `ogkalu/comic-segment-yolov8m`)
- Handles overlapping panels, irregular shapes, bleed panels

**Splash Page Handling:**
- If single full-bleed panel detected → tagged as `panel_type: splash`
- Assigned longer screen time by Agent 5

---

#### 1.2 Speech Bubble & Text Segmentation

Within each detected panel:
- Color inversion + contour detection isolates white speech bubbles
- Rule-based classifier separates three text region types:
  - **Dialogue**: Inside rounded/oval bubbles
  - **Narration**: Inside rectangular caption boxes (usually top/bottom of panel)
  - **SFX**: Large stylized text, usually outside bubbles, non-standard font size

OCR is run per-region rather than per-panel for accuracy.

---

#### 1.3 OCR Upgrade: EasyOCR → PaddleOCR

- **PaddleOCR** (free): Significantly more accurate on manhwa's stylized fonts,
  speed-comparable to EasyOCR at GPU-accelerated mode
- Install: `pip install paddlepaddle paddleocr`
- `lang='en'` for English manhwa; supports Korean (`lang='korean'`) for raw raws
- SFX text captured separately in `sfx_raw` field, not fed to scriptwriter as dialogue

---

#### 1.4 Visual Description + Emotion Extraction

VLM prompt upgraded to return structured JSON (NVIDIA NIM Llama 3.2 Vision):
```json
{
  "visual_description": "Two warriors clash mid-air above a burning city at night",
  "emotion_intensity": 8,
  "emotion_type": "tension",
  "panel_type": "action",
  "characters_visible": ["Jinwoo", "Thomas Andre"],
  "is_key_moment": true
}
```

Runs in parallel via `ThreadPoolExecutor` with thread-safe `RateLimiter` (same as v1).

---

#### 1.5 Output: `ocr_raw.json` (replaces plain text)

```json
[
  {
    "panel_id": 1,
    "panel_type": "action",
    "bounding_box": [120, 340, 890, 1100],
    "dialogue": "You think that's enough to stop me?",
    "narration": "",
    "sfx": "BOOM",
    "visual_description": "Jinwoo delivers a devastating punch, the shockwave shattering the surrounding earth",
    "emotion_intensity": 9,
    "emotion_type": "tension",
    "characters_visible": ["Jinwoo"],
    "is_key_moment": true
  }
]
```

**Inline Validation**: If more than 30% of panels return empty `dialogue` AND empty
`visual_description`, Agent 1 raises a warning and re-runs OCR at higher DPI before proceeding.

**Tech Stack**: `PaddleOCR`, `OpenCV`, `ultralytics (YOLOv8)`, NVIDIA NIM Vision, `ThreadPoolExecutor`

---

### Agent 2: Scriptwriter (`agent2_scriptwriter.py`)

**Purpose**: Transforms structured panel data into a dramatic narration script with
full audio production cues.

---

#### 2.1 Required Script Structure

Every generated script MUST follow this three-part structure:

| Section | Target Length | Rules |
|---|---|---|
| **Hook** | First 25–35 seconds | Opens mid-action or with a provocative question. NEVER starts with a recap of the previous chapter. |
| **Body** | ~80% of total runtime | Panel-by-panel narration. Skip trivial transitions. Expand on key moments. |
| **Cliffhanger Outro** | Last 15–25 seconds | Ends on the chapter's highest emotional beat. Closes with a teaser: "Next time..." |

---

#### 2.2 Production Cue Tags

Each segment in `final_script.json` carries full audio/video production cues:

```json
{
  "panel_id": 12,
  "skip": false,
  "narration": "For the first time in his life, Jinwoo felt true fear.",
  "emotion_tag": "WHISPER",
  "music_cue": "REVELATION",
  "sfx_cue": "HEARTBEAT",
  "screen_time_weight": 1.5
}
```

**Available Emotion Tags** (controls TTS prosody):
`INTENSE` | `WHISPER` | `DRAMATIC_PAUSE` | `EXCITED` | `CALM` | `SINISTER` | `SORROWFUL`

**Available Music Cues** (controls background music track selection):
`BATTLE` | `REVELATION` | `TENDER` | `SUSPENSE` | `TRIUMPH` | `SILENCE` | `MYSTERY`

**Available SFX Cues** (one-shot sound effect at panel start):
`IMPACT` | `WHOOSH` | `HEARTBEAT` | `SHATTER` | `ELECTRICITY` | `WIND` | `NONE`

`screen_time_weight` multiplier: 0.5 (skipped flash) → 2.0 (dwelt splash moment)

---

#### 2.3 Word Count Targeting

- Target: **700–850 words** for 5–7 min at ~130 WPM narration speed
- Post-generation check:
  - Under 650 words → re-prompt: *"Expand visual descriptions and emotional reactions"*
  - Over 950 words → re-prompt: *"Tighten narration, remove filler phrases"*
  - Max 2 re-prompt iterations, then accept as-is and log warning

---

#### 2.4 Memory Injection

Injects into the LLM system prompt before generation:
- Full character catalog (names, aliases, relationships, speech patterns)
- Last chapter's exact ending cliffhanger sentence
- All active plot threads
- Emotion arc trend (e.g., *"series is in rising tension phase — mirror this in tone"*)

**Tech Stack**: NVIDIA NIM (Nemotron 49B, function calling / structured JSON mode)

---

### Agent 3: Voice Generation (`agent3_voice.py`) — Major Upgrade

**Purpose**: Generates emotional, cinematic-quality narration audio.

---

#### 3.1 TTS Engine Priority

| Priority | Engine | Quality | Cost | Notes |
|---|---|---|---|---|
| 1 (Primary) | **Kokoro-82M** | ⭐⭐⭐⭐⭐ | Free, local | `pip install kokoro-onnx` — market-quality output |
| 2 (Fallback) | **Edge-TTS** | ⭐⭐⭐ | Free, cloud | Used when Kokoro not available |
| 3 (Upgrade path) | ElevenLabs API | ⭐⭐⭐⭐⭐ | Paid | Best for channel branding with fixed narrator voice |

**Kokoro voice recommendations:**
- `af_heart` — American female, warm and clear (ideal for manhwa recap)
- `am_adam` — American male, deep (good for dark action series)
- `am_echo` — American male, dramatic

---

#### 3.2 SSML Prosody Injection

Before passing to Kokoro, each narration segment is wrapped with prosody markup
derived from `emotion_tag`:

```python
EMOTION_PROSODY = {
    "INTENSE":          '<prosody rate="fast" pitch="+5%">',
    "WHISPER":          '<prosody rate="slow" volume="soft" pitch="-10%">',
    "DRAMATIC_PAUSE":   '<break time="900ms"/>',
    "EXCITED":          '<prosody rate="fast" pitch="+8%">',
    "CALM":             '<prosody rate="medium" volume="medium">',
    "SINISTER":         '<prosody rate="slow" pitch="-15%">',
    "SORROWFUL":        '<prosody rate="slow" pitch="-5%" volume="soft">'
}
```

`DRAMATIC_PAUSE` injects a silence break between the preceding sentence and the next panel.

---

#### 3.3 Audio Post-Processing

Applied to the complete narration track via `pydub`:
1. Light dynamic compression (normalize loud peaks)
2. Normalize to **-14 LUFS** (YouTube recommended loudness standard)
3. Gentle high-shelf boost (+1.5 dB at 8kHz) for voice clarity

Output: `narration.wav` (24-bit, 44.1kHz)

**Tech Stack**: `kokoro-onnx`, `edge-tts`, `pydub`, `ffmpeg`

---

### Agent 4: Subtitles (`agent4_subtitles.py`)

**Purpose**: Generates styled, panel-synced subtitles in ASS format.

---

#### 4.1 Format Upgrade: SRT → ASS (Advanced SubStation Alpha)

ASS format enables:
- Custom font face (e.g., **Bangers** or **Oswald** — matches manhwa aesthetic)
- Color by emotion: yellow (default), red (`INTENSE`), white (`WHISPER`)
- Text shadow/outline for readability on light and dark panels
- Precise positioning (bottom-center, away from action)

---

#### 4.2 Timing Alignment

- Primary: Kokoro-82M phoneme-level timestamps → word-level sync
- Fallback: Character-rate estimation (avg 15 chars/sec for English)
- All subtitle cues shifted **50ms earlier** than audio onset — feels snappier to viewer

**Tech Stack**: `ass` Python library, `kokoro-onnx` timestamps

---

### Agent 5: Video Compiler (`agent5_compiler.py`) — Major Upgrade

**Purpose**: Composites panels, audio tracks, subtitles, transitions, title cards,
and name cards into `final_video.mp4`.

---

#### 5.1 Panel Screen Time (Type-Aware)

| Panel Type | Base Screen Time | Notes |
|---|---|---|
| Splash page | 5.0 – 7.0 sec | Holds for visual impact |
| Action panel | 1.5 – 3.0 sec | Rapid-fire pacing |
| Dialogue panel | 2.5 – 4.0 sec | Time proportional to dialogue length |
| Establishing shot | 3.0 – 5.0 sec | Let viewer absorb the location |
| Reaction panel | 1.0 – 2.0 sec | Quick emotional beat |
| Skipped panel | 0.3 sec | Flash only — visual continuity, no narration |

Final duration for each panel = `base_time × screen_time_weight` from `final_script.json`.

---

#### 5.2 Transitions (Scene-Aware)

| Trigger Condition | Transition Type | Duration |
|---|---|---|
| Default panel switch | Crossfade | 0.15 sec |
| `music_cue: BATTLE` panels | Hard cut | 0 sec |
| Chapter title card → panel 1 | Fade from black | 0.5 sec |
| Last panel → outro card | Fade to black | 0.5 sec |
| `sfx_cue: IMPACT` panel | White flash frame | 2 frames |
| Location change (new location in memory) | Wipe (left→right) | 0.3 sec |
| Flashback panel (detected via VLM) | Desaturate + vignette overlay | On panel duration |

---

#### 5.3 Audio Layering (Three-Track Mix)

```
Track 1: Voice (narration.wav)              0 dB constant
Track 2: Background Music                   -18 dB under dialogue
                                            -10 dB under skipped panels
                                            -8 dB under title cards
Track 3: SFX (one-shot per sfx_cue)        -12 dB, triggered at panel start timestamp
```

**Music selection**: Local free library organized by cue type (see Section 6).
Volume ducking handled by FFmpeg `asendcmd` + `volume` filter.

---

#### 5.4 Visual Enhancements

**Ken Burns — Upgraded Focal Logic:**
- Replaces gradient saliency with **face detection** (`face_recognition` library, free)
- Detects face bounding box within panel → focal point = face center
- If no face found → falls back to top-25% gradient saliency (v1 behavior)
- Pan/zoom always keeps focal point within safe 80% of frame
- Action panels: faster zoom rate; establishing shots: slow drift

**Impact Frames:**
- On `sfx_cue: IMPACT` → inject 2 white flash frames at panel start
- On `sfx_cue: SHATTER` → inject 1 red-tinted flash frame

**Chapter Title Card (3 seconds, auto-generated):**
- Black background
- Series name (top, small, colored)
- "Chapter X — Title" (large, bold, white)
- Fade in/out at 0.5s each end
- Sourced from `chapter_meta.json`

**Character Name Cards (lower-third overlay):**
- Semi-transparent dark band at bottom of panel
- Character's display name + current status
- Shown only on **first appearance of each character per chapter**
- Data sourced from `memory.get_character_intro_card(name)`
- Example: `SUNG JINWOO | Shadow Monarch | S-Rank Hunter`

**Per-Panel Color Grading (LUT-based):**

| `emotion_type` | LUT Style |
|---|---|
| `tension` | High contrast, slightly desaturated, cool shadows |
| `battle` | Aggressive contrast, boosted reds, desaturated mid-tones |
| `tender` | Warm golden grade, lifted shadows |
| `suspense` | Cool blue/teal tint, crushed blacks |
| `triumph` | High saturation, warm highlights |
| `neutral` | Subtle warmth only |

LUTs applied as FFmpeg `lut3d` filter using free Cinematic LUT packs (DaVinci Resolve free LUTs).

---

#### 5.5 Encoding

- **GPU available**: NVENC H.264, CRF-equivalent QP 18, `p4` preset
- **CPU fallback**: libx264, CRF 18, `fast` preset
- **Output spec**: 1920×1080, 30fps, AAC audio 320kbps, YouTube-optimized

**Tech Stack**: `FFmpeg`, `MoviePy`, `PIL/Pillow`, `NumPy`, `face_recognition`, `pydub`

---

### Agent 6: Thumbnail Generator (`agent6_thumbnail.py`) — NEW

**Purpose**: Generates a click-optimized YouTube thumbnail automatically.

**Process:**
1. Scan `ocr_raw.json` for panel with highest `emotion_intensity` AND `is_key_moment: true`
2. Load that panel image, crop to 16:9 (expand canvas with blurred background fill if needed)
3. Apply high-contrast color grade: +30% saturation, HDR-style tone mapping (PIL)
4. Overlay chapter title text: large bold font (Bangers), white text with black stroke
5. Optional: series watermark/logo in bottom-right corner

**Output**: `thumbnail.png` (1280×720, <2MB for YouTube upload)

**Tech Stack**: `PIL/Pillow`, `NumPy`, `OpenCV`

---

### Memory & Continuity Module (`memory.py`) — Major Upgrade

**Purpose**: The persistent "brain" of the pipeline, tracking everything across all chapters.

---

#### Memory Schema v2 (`memory.json`)

```json
{
  "series_title": "Solo Leveling",
  "total_chapters_processed": 14,

  "character_catalog": {
    "Jinwoo": {
      "aliases": ["Shadow Monarch", "Sung Jinwoo"],
      "current_status": "S-Rank Hunter",
      "current_arc": "Monarch War",
      "relationships": {
        "Jinha": "friend",
        "Thomas Andre": "rival",
        "Beru": "shadow soldier"
      },
      "speech_pattern": "calm, rarely emotional, speaks in short declarative sentences",
      "appearance_description": "black hair, dark eyes, shadow aura, tall",
      "primary_color_palette": ["#1a1a2e", "#16213e", "#0f3460"],
      "power_level_summary": "Strongest hunter alive; controls shadows",
      "first_appeared_chapter": 1,
      "last_chapter_visible": 14
    }
  },

  "locations_catalog": {
    "Double Dungeon": {
      "introduced_chapter": 2,
      "significance": "Site of Jinwoo's awakening",
      "last_visited_chapter": 2
    }
  },

  "plot_threads": [
    {
      "thread_id": "monarch_war",
      "description": "The war between Monarchs and Rulers approaches",
      "status": "active",
      "introduced_chapter": 10,
      "last_referenced_chapter": 14
    },
    {
      "thread_id": "father_fate",
      "description": "Jinwoo's father disappeared on a Gate mission",
      "status": "unresolved",
      "introduced_chapter": 5,
      "last_referenced_chapter": 11
    }
  ],

  "emotion_arc": [
    {"chapter": 1, "dominant_emotion": "curiosity", "intensity": 4},
    {"chapter": 10, "dominant_emotion": "dread", "intensity": 7},
    {"chapter": 14, "dominant_emotion": "tension", "intensity": 9}
  ],

  "chapter_endings": {
    "chapter_13": "Jinwoo stands alone before the Gate, the Rulers' words echoing in his mind — 'You are the final key.'",
    "chapter_14": "[updated after chapter 14 processing]"
  },

  "global_synopsis": "Sung Jinwoo, once the weakest E-Rank hunter, awakens a unique 'System' that allows him to grow without limit...",

  "series_arc_position": "early_climax"
}
```

---

#### Memory API (Public Methods)

```python
memory.get_character_catalog()
# Returns full character dict for scriptwriter system prompt injection

memory.get_context_for_chapter()
# Returns: last chapter ending + active plot threads + emotion arc trend
# Used by Agent 2 system prompt

memory.get_character_intro_card(name: str) -> dict
# Returns: {"display_name": "SUNG JINWOO", "status": "S-Rank Hunter | Shadow Monarch"}
# Used by Agent 5 for name card overlays

memory.get_active_plot_threads() -> list
# Returns all threads with status "active" or "unresolved"

memory.get_emotion_arc_trend() -> str
# Returns: "rising" | "falling" | "stable" | "climax"
# Used to bias music cue selection in Agent 2

memory.update_chapter(chapter_number: int, chapter_data: dict)
# Updates all fields after a chapter is fully processed
# Feeds new character states, new plot threads, chapter ending cliffhanger
```

---

## 5. Full Technology Stack — v2

| Layer | Tool | Cost | Notes |
|---|---|---|---|
| Language | Python 3.10+ | Free | — |
| Panel Detection | OpenCV + YOLOv8 (`ultralytics`) | Free | HuggingFace weights |
| OCR | PaddleOCR | Free | `pip install paddlepaddle paddleocr` |
| Vision LLM | NVIDIA NIM (Llama 3.2 Vision) | Free tier | Structured JSON output |
| Script LLM | NVIDIA NIM (Nemotron 49B) | Free tier | Function calling |
| TTS (Primary) | Kokoro-82M (`kokoro-onnx`) | Free, local | Near-ElevenLabs quality |
| TTS (Fallback) | Edge-TTS | Free, cloud | — |
| Video | FFmpeg + MoviePy | Free | — |
| Image Processing | PIL/Pillow + OpenCV | Free | — |
| Audio Processing | pydub | Free | — |
| Face Detection | face_recognition (dlib) | Free | `pip install face_recognition` |
| Subtitles | ASS format (`ass` Python lib) | Free | — |
| Color LUTs | DaVinci Resolve Free LUT Packs | Free | Apply via FFmpeg `lut3d` |
| Background Music | YouTube Audio Library / Pixabay | Free | Pre-download by cue category |
| SFX | Freesound.org bulk download | Free | Organized by: impact, whoosh, etc. |
| PDF Input | PyMuPDF (`fitz`) | Free | `pip install pymupdf` |
| Memory Store | JSON (upgradeable to SQLite) | Free | SQLite when series > 50 chapters |

---

## 6. Free Asset Library Setup

Pre-build a local asset library before running the pipeline:

```
assets/
├── music/
│   ├── battle/          ← Intense, driving tracks (YouTube Audio Library)
│   ├── revelation/      ← Orchestral swells
│   ├── tender/          ← Soft piano/strings
│   ├── suspense/        ← Ambient tension
│   ├── triumph/         ← Epic victory
│   └── silence/         ← Empty 60-sec audio (no music mode)
├── sfx/
│   ├── impact/          ← Heavy hit sounds (Freesound.org)
│   ├── whoosh/          ← Air movement
│   ├── heartbeat/       ← Tension buildup
│   ├── shatter/         ← Glass/bone breaking
│   ├── electricity/     ← Power-up sounds
│   └── wind/            ← Ambient atmosphere
└── luts/
    ├── tension.cube
    ├── battle.cube
    ├── tender.cube
    ├── suspense.cube
    └── triumph.cube
```

Music selection from each folder: random shuffle per chapter to avoid repetition.

---

## 7. Pipeline Execution Flow — v2 Detail

```
python orchestrator.py --series "Solo Leveling" --source url --url "https://..."
                                                 --source pdf --pdf "/path/to/ch14.pdf"

Step 1:  agent0_scraper.py
         → scraped_images/ (48 PNGs)
         → chapter_meta.json

Step 2:  agent1_extractor.py
         → Panel detection (contour → YOLOv8 fallback)
         → Per-bubble OCR (PaddleOCR)
         → VLM visual + emotion description (NIM, parallel threads)
         → VALIDATE: >70% panels have description? Proceed. Else re-run at higher DPI.
         → ocr_raw.json

Step 3:  memory.get_context_for_chapter()
         → Returns character catalog + last cliffhanger + plot threads

Step 4:  agent2_scriptwriter.py
         → Generates Hook + Body + Cliffhanger Outro
         → Word count check (650–950 target), max 2 re-prompts
         → VALIDATE: script has hook section? Has outro section? Has music_cue on all panels?
         → final_script.json + final_script.txt

Step 5:  agent3_voice.py
         → SSML prosody wrapping per emotion_tag
         → Kokoro-82M synthesis (fallback: edge-tts)
         → Audio post-processing (-14 LUFS normalization)
         → narration.wav

Step 6:  agent4_subtitles.py
         → Word-level timestamps from Kokoro
         → ASS subtitle generation with styling
         → subtitles.ass

Step 7:  agent5_compiler.py
         → Chapter title card (3 sec)
         → Panel loop: Ken Burns (face-anchored) + scene-aware transitions
             + character name cards on first appearance
             + per-panel LUT color grade
             + impact flash frames on IMPACT/SHATTER cues
         → Three-track audio mix (voice + music + sfx with ducking)
         → ASS subtitle burn-in
         → Outro card (2 sec fade to black)
         → FFmpeg encode (NVENC or libx264)
         → final_video.mp4

Step 8:  agent6_thumbnail.py
         → Highest emotion_intensity panel selected
         → 16:9 crop + HDR-style grade + title text overlay
         → thumbnail.png

Step 9:  memory.update_chapter()
         → Updates character statuses, plot threads, chapter ending, emotion arc
         → memory.json saved for chapter N+1
```

---

## 8. Roadmap — v3 Future Enhancements

1. **YouTube API Auto-Upload**: Upload `final_video.mp4` + `thumbnail.png` with
   auto-generated title, description, tags, and chapter playlist assignment

2. **Voice Consistency**: Fine-tune Kokoro on a fixed narrator voice recording (10–30 min)
   for consistent channel identity across all uploads

3. **Parallel Chapter Batch**: Queue and process multiple chapters with isolated workers,
   shared memory access (thread-safe reads, chapter-locked writes)

4. **SQLite Memory Backend**: Replace JSON memory with SQLite for faster queries
   when series exceed 50 chapters

5. **Dynamic Intro (<5 sec)**: Series-specific animated intro card rendered via
   `moviepy` with series title + logo animation

6. **Quality Scorer**: Lightweight local model (or LLM self-critique) scores narration
   quality and flags chapters below threshold for manual review

7. **Multi-series Isolation**: Separate `memory/` namespace per series slug,
   auto-detected from `chapter_meta.json`

8. **Raw Korean/Japanese Support**: PaddleOCR Korean mode + translation pass
   (NIM or Google Translate free tier) before scriptwriting
