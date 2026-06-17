# Plan: Image-Only Panel Video with Background Blur

**Date:** 2026-06-07
**Scope:** `agents/agent5_compiler.py` (FFmpeg filter chain rewrite) + small touch-points in `agents/agent2_scriptwriter.py` (panel-order lock) and `config/settings.json` (new blur knobs).
**Out of scope:** Subtitles, voice, BGM, project/frame management — those are handled by separate plans.

---

## 0. Content-Fidelity Rule (locked-in)

> All narration, scene descriptions, and on-screen text shown in the final video MUST derive from the OCR'd panel text captured in `agent1_extractor.py`. The LLM (and any future NIM ensemble) is a **rephraser**, never an author. No invented dialogue, no invented plot beats, no invented character names.

This rule is enforced in two places:

1. **`agent2_scriptwriter.py`**: the system prompt is augmented with a hard rule and a post-generation guard (substring/semantic overlap check against the OCR text per scene). If a generated line does not overlap with any source sentence, the scene is flagged for HITL review.
2. **`docs/code_review_findings.md` MED-5 follow-up**: the "empty-OCR fallback" currently invents a generic line. After this plan, an empty OCR forces the scene to be **skipped** (background-blur Ken Burns of the panel + silence), never a generated stand-in.

---

## 1. Goal

Convert the per-panel video segment from "panel + text overlay" into:

> **[ blurred-panel background @ 1920x1080, slowly drifting ] + [ sharp-panel foreground, also 1920x1080, with Ken Burns zoompan ] + voiceover + BGM** — no burned-in text.

The text overlay removal is the primary change; the background-blur fill is the replacement (so the frame is never letterboxed or stretched on a 16:9 canvas).

---

## 2. Current Behaviour (baseline)

From `agent5_compiler.py` re-read on 2026-06-06:

- `EFFECT_FILTERS` has empty strings for `zoom_in`, `zoom_out`, `shake` (LOW-6 in audit).
- `_build_filter_complex(panel, duration, ...)` builds a `zoompan` filter that scales the panel to 1920x1080 **via stretch** (no `force_original_aspect_ratio`), with a slow `0.0004` zoom rate (HIGH follow-up: too subtle, change to `0.0015`).
- `_add_subtitle_overlay()` burns SRT subtitles into the video (uses `subtitles=` filter).
- A second pass adds BGM with `amix` + `volume`=0.19.
- The text overlay branch lives in `_overlay_text()` which renders captions as `drawtext` on the panel.

**Problem:** the text overlay is what the user wants removed. The new behaviour is the "blur background + sharp foreground" split.

---

## 3. New Filter Complex

For one panel clip:

```text
[0:v] setpts=PTS-STARTPTS,
      scale=1920:1080:force_original_aspect_ratio=increase,
      crop=1920:1080,
      gblur=sigma=40                  [bg];

[0:v] scale=1920:1080:force_original_aspect_ratio=decrease,
      pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black,
      zoompan=z='min(zoom+0.0015,1.15)':d=<duration*fps>:s=1920x1080:fps=30,
      setpts=PTS-STARTPTS             [fg];

[bg][fg] overlay=0:0:format=auto     [v]
```

Notes:
- `gblur` with `sigma=40` matches the look in Adobe Premiere's "Gaussian Blur" default for blurred-background plates.
- The foreground preserves the panel's aspect ratio (no stretch) and is padded to 1920x1080.
- `zoompan` `d` is computed as `int(duration * 30)` (existing 30 fps).
- Foreground zoom caps at `1.15x` to avoid visible pixelation.

Voice is `0:a` from input (2), BGM is `1:a` from input (1), amix already exists downstream — no change.

---

## 4. Code Changes (file-by-file)

### 4.1 `agents/agent5_compiler.py`

| Region | Change |
|---|---|
| `EFFECT_FILTERS` dict | Remove `zoom_in/zoom_out/shake` text-overlay paths; add `blur_bg` filter preset. |
| `_build_filter_complex()` | Replace single `zoompan` branch with the 2-input split above. New signature: `_build_filter_complex(panel_path, duration, effect_key="blur_bg")`. |
| New helper `_resolve_blur_sigma()` | Read from `config/settings.json` → `video.blur_sigma` (default 40, range 10–80). |
| New helper `_resolve_zoom_rate()` | Read from `config/settings.json` → `video.ken_burns_zoom_rate` (default `0.0015`, up from `0.0004`). |
| `_overlay_text()` | **Deleted.** No text burned into the panel video. |
| `_add_subtitle_overlay()` | **Deleted** for the panel video. Subtitles remain a separate product (see §6). |
| `_compile_panel()` | Call the new filter complex; write `intermediate/<panel_id>.mp4` (H.264, CRF 18). |
| New helper `_concat_panels()` | Uses FFmpeg concat demuxer (NOT re-encode) on the panel segments; replaces the per-panel re-encode loop (HIGH-6 in audit). |

### 4.2 `config/settings.json` (additive, no overwrite)

```jsonc
"video": {
  "blur_sigma": 40,           // gblur sigma for background
  "blur_enabled": true,       // master switch; false reverts to current behaviour
  "ken_burns_zoom_rate": 0.0015,
  "ken_burns_zoom_max": 1.15,
  "burn_subtitles": false,    // always false for the panel product
  "burn_text_overlay": false  // always false
}
```

No keys removed; defaults preserve backward compatibility.

### 4.3 `agents/agent2_scriptwriter.py` (small touch)

In the per-scene generation step, append a hard prompt suffix:

```text
"STRICT RULE: Rephrase only what is on the panel. Do not invent dialogue, plot, or character names that are not present in the OCR text provided. If the panel contains no text, output [SILENT SCENE] and do not generate a line."
```

This pairs with the `blur_bg` filter to produce a silent-ken-burns clip for empty-OCR panels (closes MED-5).

---

## 5. Verification

| Check | How |
|---|---|
| No text burned in | `ffprobe -show_entries stream=codec_name,nb_frames <clip>`; run Tesseract OCR on a sampled frame; assert zero text lines. |
| Background blur present | Sample a 32x32 region at the four corners; assert pixel variance > 5 (blurred, not solid color) and < 200 (blurred, not sharp). |
| Foreground sharp | Crop a 256x256 center region; assert pixel variance > 500. |
| Ken Burns active | Compute frame-to-frame SSIM over the segment; assert < 0.999 (i.e. motion present). |
| Aspect ratio preserved | `ffprobe -show_entries stream=width,height` returns `1920/1080`; sample 4 corner pixels; assert non-stretched by checking that no edge pixel is a uniform color across a 50-px line. |
| 30 fps maintained | `ffprobe -show_entries stream=r_frame_rate` returns `30/1`. |
| Voiceover preserved | `ffprobe -show_entries stream=codec_type` includes `audio`; duration matches input. |
| BGM ducking | RMS of audio during BGM should be ≤ 1.2× RMS of audio during pure voice segments. |

Run with `verify_manhwa_pipeline.py` extended with the above asserts; existing 600x800 mock PDF gives 2 panels → 2 clips to test.

---

## 6. Open Questions (need user confirmation)

1. **Subtitles in the panel product?** "Image alone (no text)" was interpreted as "no text burned into the panel video." If subtitles are also unwanted for this product, delete `agent4_subtitles.py` from the panel pipeline. If subtitles are wanted, the SRT goes into a separate sub-track (player-side) or a separate product. **Default if no answer:** subtitles OFF for the panel product, separate sub-track delivered as `.srt` alongside the `.mp4`.
2. **Panel video length?** Currently each panel = 4 s. Ken Burns on a single panel rarely justifies 4 s of motion. Recommend reducing to 2.5–3 s per panel and increasing panel density. **Default if no answer:** keep 4 s for now (backward compat).
3. **Per-panel image analyzer hook** (separate plan) — should the image analyzer be the source of the panel crop fed to this filter, or does it score after the filter? **Default if no answer:** score before (pick the best panel crop in `agent1_extractor.py`, then feed that single image to this filter).

---

## 7. Stage Gates

| Gate | Pass criteria |
|---|---|
| G1 — Filter chain unit test | `_build_filter_complex()` returns a valid filtergraph for a 600x800 panel, 4 s, 30 fps; `ffmpeg -f lavfi -i nullsrc -filter_complex <graph> -frames:v 1 -f null -` exits 0. |
| G2 — Visual asserts | All 8 checks in §5 pass on the mock PDF's 2 panels. |
| G3 — Backward compat | With `blur_enabled=false`, the old filter chain still produces a video identical (within SSIM 0.99) to the pre-change output. |
| G4 — Content-fidelity guard | For the 2 mock panels, `agent2_scriptwriter.py` produces narration that has ≥ 60% token overlap with the OCR text per scene. |

G4 fails fast and is the test that protects the "content from manhwa only" rule.

---

## 8. Rollout

1. Land the new `video.*` config keys (`blur_enabled=true` default).
2. Land the `_build_filter_complex()` rewrite behind the `blur_enabled` flag.
3. Land the content-fidelity guard in `agent2_scriptwriter.py`.
4. Land the silent-scene path (empty OCR → `[SILENT SCENE]` → blur-bg Ken Burns of the panel + silence).
5. Run the 4 gates; only then flip the default and remove the old code paths in a follow-up PR.
