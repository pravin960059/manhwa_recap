# Manhwa Pipeline Summary

## Goal
Test and improve VLM OCR for manhwa panels, fix panel cropping bugs, and evaluate NVIDIA NIM models.

## Constraints
- All VLM/TTS must use existing NVIDIA NIM API key (no new services)
- GTX 1650 cannot run Ampere+ local TTS models
- Edge-TTS is the fallback when NIM TTS fails (Parakeet-TTS 404s)

## Pipeline Status
- **Chapter 0**: Full pipeline run ✓ — 144 panels → 139 compiled → 26.8 MB, 349s (5:49) video
- **Chapter 109**: Full pipeline run ✓ — 146 panels → 137 compiled → 53.2 MB, 911s (~15min) video

### Results Summary

| Chapter | Panels | Narration | Skipped | Words | Audio (s) | Video (MB) | 
|---------|--------|-----------|---------|-------|-----------|------------|
| 0 | 144→139 | 26 panels | 5 | 822 | 349 | 26.8 |
| 109 | 146→137 | 80 panels | 9 | 2061 | 911 | 53.2 |

### Agent Performance (Chapter 0)
- **Agent1 (EasyOCR)**: 1:49 crop + 1:18 OCR = ~3:07 — found text in 45/144 panels
- **Agent2 (LLM script)**: 80 included, 9 skipped = 89 accounted (rest silent)
- **Agent3 (TTS)**: Edge-TTS fallback (NIM Parakeet-TTS 404s)
- **Agent4 (subtitles)**: Uses Edge-TTS word timings directly
- **Agent5 (compiler)**: 137 panels, h264_nvenc, single-pass mode

## Known Issues
- **Llama-3.2-11b-vision-instruct**: refuses OCR on ~40% of panels ("I'm sorry, but I can't assist with that request")
- **PaliGemma (NIM endpoint)**: even with correct `"ocr"` prompt prefix, still unreliable — ~60% numeric junk, ~25% real text
- **NIM TTS**: Parakeet-TTS endpoint 404s, no working cloud TTS on existing API key
- **Agent6 `--chapter 0` bug**: Python `if chapter:` treats `0` as falsy → defaults to chapter 1

## Key Decisions
- Neither VLM model on NIM works reliably for manhwa OCR; stay with EasyOCR
- PaliGemma's correct prompt format is just `"ocr"` prefix in content string
- Panel cropper needs 3+ consecutive background rows minimum for a gutter
- Pipeline is functional end-to-end; quality is OCR-limited
- Chapter 109 agent2 took ~15 min for the NIM LLM to process 93 lines across 5 batches
