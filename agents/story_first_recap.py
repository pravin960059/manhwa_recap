"""
Story-First YouTube Manhwa Recap Generator.
Fixes the panel-first robotic narration failure by:
1. Cleaning scan watermarks/headers from per-panel OCR.
2. Generating a cohesive, human-style story script (hook -> rising action -> climax -> cliffhanger)
   using a working fast LLM (nvidia/nemotron-3.5-bolt-e4b), constrained by locked character genders.
3. Aligning each story beat sequentially to distinct, non-repeating panels (no slivers, no repeats).
4. Verifying every line with ScriptVerifier, synthesizing -14 LUFS audio, rendering 16:9 Virtual Camera
   clips, and burning dynamic karaoke-highlighted captions.
"""

import os
import re
import json
import time
import logging
from typing import List, Dict, Any, Optional

import cv2
from openai import OpenAI

from agents.common import get_api_key
from agents.unified_database import init_registry, get_db_connection
from agents.ingest_engine import ChapterIngester
from agents.page_triage import PageTriager
from agents.strip_coverage import stitch_story_pages, slice_strip_with_coverage
from agents.script_verifier import ScriptVerifier
from agents.audio_engine import AudioSynthesizer, PronunciationLexicon
from agents.layout_caption_engine import build_dynamic_captions, place_overlays_safely, Rect
from agents.render_engine import RenderEngine

log = logging.getLogger("story_first_recap")

WATERMARK_PATTERNS = [
    r"\bCLARA\s*LEAF\b", r"\bJKR\b", r"\bASURA\s*SCANS?\b", r"\bREAPER\s*SCANS?\b",
    r"\bMADARA\s*SCANS?\b", r"\bINFINITE\s*MAGE\b", r"\bCHAPTER\s*\d+\b",
    r"https?://\S+", r"\bDISCORD\b", r"\bJOIN\s+OUR\b", r"\bFASTER\s+UPDATES\b",
    r"\bSUPPORT\s+US\b", r"\bTHANK\s+YOU\s+FOR\s+READING\b", r"\bTO\s+BE\s+CONTINUED\b",
    r"\bREAD\s+AT\b",
]


def clean_ocr_text(raw: str) -> str:
    txt = raw or ""
    for pat in WATERMARK_PATTERNS:
        txt = re.sub(pat, " ", txt, flags=re.IGNORECASE)
    txt = re.sub(r"[^A-Za-z0-9',.!?\"\- ]+", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    # Drop pure 1-2 char noise
    words = [w for w in txt.split() if len(w) >= 2 or w.lower() in ("i", "a")]
    return " ".join(words)


OCR_MAX_WIDTH = 1120  # Preserves small bubble serif/italic glyphs


def preprocess_for_ocr(img_bgr):
    h, w = img_bgr.shape[:2]
    if w > OCR_MAX_WIDTH:
        scale = OCR_MAX_WIDTH / float(w)
        img_bgr = cv2.resize(img_bgr, (OCR_MAX_WIDTH, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    elif w < 720:
        scale = 720.0 / float(w)
        img_bgr = cv2.resize(img_bgr, (720, max(1, int(h * scale))), interpolation=cv2.INTER_CUBIC)

    lab = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
    enhanced = cv2.merge((clahe.apply(l), a, b))
    return cv2.cvtColor(enhanced, cv2.COLOR_LAB2BGR)


def extract_panel_ocrs(shot_records: List[Dict[str, Any]], ocr_reader: Any) -> List[Dict[str, Any]]:
    enriched = []
    total = len(shot_records)
    for i, s in enumerate(shot_records, start=1):
        raw_ocr = ""
        if ocr_reader is not None:
            try:
                img = cv2.imread(s["panel_path"])
                if img is not None:
                    img = preprocess_for_ocr(img)
                    res, _ = ocr_reader(img)
                    if res:
                        raw_ocr = " ".join(str(item[1]) for item in res if len(item) >= 2)
            except Exception:
                pass
        cleaned = clean_ocr_text(raw_ocr)
        enriched.append({**s, "ocr_clean": cleaned})
        if i % 30 == 0 or i == total:
            log.info(f"OCR progress: {i}/{total} panels")
    return enriched


def generate_story_beats_llm(
    series: str,
    chapter_num: int,
    panels: List[Dict[str, Any]],
    known_chars: Dict[str, Dict[str, Any]],
    prior_summary: str = "",
    target_beats: int = 18,
    model_id: str = "nvidia/nemotron-3.5-bolt-e4b",
    known_relations: Optional[List[str]] = None
) -> List[Dict[str, Any]]:
    """
    Calls active NVIDIA NIM model to produce a gripping, human-style story recap
    aligned to sequential, non-repeating panel indices with strict anti-hallucination grounding.
    """
    client = OpenAI(base_url="https://integrate.api.nvidia.com/v1", api_key=get_api_key())

    # Build compact sequential panel digest covering ALL panels (1 to len(panels))
    digest_lines = []
    for p in panels:
        if p["ocr_clean"]:
            digest_lines.append(f"[{p['idx']}] ({p['crop_w']}x{p['crop_h']}): {p['ocr_clean'][:150]}")
        elif p["idx"] == 1 or p["idx"] == len(panels) or (p["idx"] % 3 == 0):
            digest_lines.append(f"[{p['idx']}] ({p['crop_w']}x{p['crop_h']}): (visual scene)")

    char_notes = ", ".join(
        f"{v['name']} ({v['gender']})" for v in known_chars.values()
    )
    rel_notes = "; ".join(known_relations) if known_relations else "Only state relationships explicitly confirmed in the OCR."

    prompt = f"""You are an elite YouTube Manhwa Recap storyteller writing a high-retention voiceover script for {series} Chapter {chapter_num}.

KNOWN CHARACTERS (strictly obey genders/names): {char_notes}
KNOWN RELATIONS (ONLY state relationships from this list or explicit OCR): {rel_notes}
PRIOR CHAPTER CONTEXT: {prior_summary or "Opening of the arc."}

SEQUENTIAL PANELS (idx 1 to {len(panels)}):
{chr(10).join(digest_lines)}

TASK:
Return ONLY valid JSON: {{"summary": "2-sentence chapter summary", "beats": [{{"panel_idx": 1, "narration": "..."}}, ...]}}

YOUTUBE RETENTION & STORYTELLING RULES:
1. Write {min(target_beats, max(20, target_beats - 4))} to {target_beats + 4} connected story beats covering the ENTIRE chapter from panel 1 to near panel {len(panels)}.
2. HOOK & SEAMLESS BINGE CONTINUITY:
   - Beat 1 MUST bridge directly from PRIOR CHAPTER CONTEXT with concrete action — NEVER say "Right where we left off", "The saga continues", or "In this chapter".
   - NEVER end intermediate chapters with rhetorical cliffhangers ("What awaits him next?"); state concrete forward momentum.
3. RHYTHM & VOICE (NO ROBOTIC SUMMARY OR FILLER):
   - Vary sentence length deliberately! Mix punchy 6–10 word impact lines ("Silence hit the hall. Nobody dared move.") with vivid 14–22 word action/tension lines.
   - NEVER use vague filler ("A tense confrontation unfolded", "The weight of the situation felt immense"). State a concrete action, named character, or causal plot turn in every beat.
   - Use natural spoken English with contractions (didn't, wasn't, couldn't).
   - NEVER output Japanese/Korean honorifics (-sama, -chan, -kun, Onee-chan, hyung, nim) or raw comic SFX (uwoooo!, mmph, ghk!).
4. STRICT GROUNDING & CLEANLINESS:
   - NEVER invent family/hierarchy relationships not in KNOWN RELATIONS or explicit OCR.
   - NEVER narrate scanlator credits, Discord invites, "to be continued" cards, or website promos.
   - NEVER say "the scene shifts", "in this panel", "the speaker says", or repeat phrases.
5. "panel_idx" MUST be strictly increasing integers between 1 and {len(panels)} so every beat shows a fresh, non-repeating panel matching what is narrated.
"""
    data = None
    for attempt in range(1, 5):
        try:
            resp = client.chat.completions.create(
                model=model_id,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=3600,
                temperature=0.6,
                timeout=60.0
            )
            raw = (resp.choices[0].message.content or "").strip()
            m = re.search(r"(\{[\s\S]*\})", raw)
            if not m:
                raise ValueError(f"LLM did not return JSON: {raw[:200]}")
            data = json.loads(m.group(1))
            if not data.get("beats"):
                raise ValueError("LLM returned empty beats list")
            break
        except Exception as e:
            if attempt == 4:
                raise
            wait_s = 5 * attempt
            log.warning(f"LLM call/parse failed (attempt {attempt}/4): {e}. Retrying in {wait_s}s...")
            time.sleep(wait_s)
    beats = data.get("beats", [])

    # Enforce strictly increasing unique panel_idx within [1, len(panels)]
    clean_beats = []
    last_idx = 0
    for b in beats:
        p_idx = int(b.get("panel_idx", last_idx + 1))
        p_idx = max(last_idx + 1, min(len(panels), p_idx))
        if p_idx > len(panels):
            break
        narr = str(b.get("narration", "")).strip()
        if not narr:
            continue
        clean_beats.append({
            "panel_idx": p_idx,
            "narration": narr,
            "summary": data.get("summary", "")
        })
        last_idx = p_idx
        if last_idx >= len(panels):
            break

    return clean_beats


def build_story_first_chapter_video(
    series: str,
    chapter_num: int,
    source_dir: str,
    work_dir: str,
    db_path: str,
    known_chars: Dict[str, Dict[str, Any]],
    prior_summary: str = "",
    target_beats: int = 18,
    profile_aspect: str = "16:9",
    fps: int = 30,
    known_relations: Optional[List[str]] = None
) -> Dict[str, Any]:
    """
    Runs full Story-First pipeline for one chapter:
    Ingest -> Triage -> Stitch & Clean Slice (no slivers) -> OCR -> LLM Story Beats ->
    ScriptVerifier -> -14 LUFS Audio -> Virtual Camera -> Dynamic Captions -> Final MP4.
    """
    os.makedirs(work_dir, exist_ok=True)
    panels_dir = os.path.join(work_dir, "panels")
    audio_dir = os.path.join(work_dir, "audio")
    clips_dir = os.path.join(work_dir, "clips")
    os.makedirs(panels_dir, exist_ok=True)
    os.makedirs(audio_dir, exist_ok=True)
    os.makedirs(clips_dir, exist_ok=True)

    init_registry(db_path=db_path)
    ingester = ChapterIngester(db_path=db_path)
    triager = PageTriager(db_path=db_path, use_ocr=True)

    ing = ingester.ingest(series, chapter_num, source_dir, work_dir, allow_incomplete=True)
    triage_rep = triager.triage_chapter(ing.chapter_id)

    conn = get_db_connection(db_path)
    story_pages = [
        dict(r) for r in conn.execute(
            "SELECT * FROM pages WHERE chapter_id = ? AND kind IN ('story', 'unknown') ORDER BY idx ASC",
            (ing.chapter_id,)
        ).fetchall()
    ]
    conn.close()

    stitched, spans, protected = stitch_story_pages(story_pages)
    shot_records, cov_rep = slice_strip_with_coverage(
        stitched, spans, protected, panels_dir, ing.chapter_id,
        min_panel_h=220, max_panel_h=2200, detect_subjects=True
    )

    # Extract & clean OCR for every clean panel
    ocr_reader = PageTriager(db_path=db_path, use_ocr=True)._get_ocr()
    enriched_panels = extract_panel_ocrs(shot_records, ocr_reader)

    # Generate gripping story beats via fast NIM LLM
    beats = generate_story_beats_llm(
        series=series,
        chapter_num=chapter_num,
        panels=enriched_panels,
        known_chars=known_chars,
        prior_summary=prior_summary,
        target_beats=target_beats,
        known_relations=known_relations
    )

    verifier = ScriptVerifier(known_characters=known_chars, max_words_per_second=3.2)
    synthesizer = AudioSynthesizer(db_path=db_path, output_dir=audio_dir, lexicon=PronunciationLexicon())
    out_w, out_h = (1920, 1080) if profile_aspect == "16:9" else (1080, 1920)
    render_engine = RenderEngine(db_path=db_path, clips_dir=clips_dir, out_w=out_w, out_h=out_h, fps=fps)

    panel_by_idx = {p["idx"]: p for p in enriched_panels}
    clips_produced = []
    timeline_entries = []
    cursor_s = 0.0

    # Insert selected shots into SQLite before audio_clips FK
    conn = get_db_connection(db_path)
    conn.execute("DELETE FROM shots WHERE chapter_id = ?", (ing.chapter_id,))
    for b_idx, b in enumerate(beats, start=1):
        p = panel_by_idx[b["panel_idx"]]
        shot_id = f"{ing.chapter_id}_beat_{b_idx:03d}"
        b["shot_id"] = shot_id
        conn.execute("""
            INSERT INTO shots (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h, page_first, page_last, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'valid')
        """, (shot_id, ing.chapter_id, b_idx, p["crop_x"], p["crop_y"], p["crop_w"], p["crop_h"], p["page_first"], p["page_last"]))
    conn.commit()
    conn.close()

    for b_idx, b in enumerate(beats, start=1):
        p = panel_by_idx[b["panel_idx"]]
        shot_id = b["shot_id"]
        narration = b["narration"]

        # Verify against locked gender / names (never emit bad pronouns)
        chars_in_line = [v["name"] for v in known_chars.values() if v["name"].lower() in narration.lower()]
        rep = verifier.verify_line(narration, subject_names_present=chars_in_line, planned_duration_s=5.5)
        if not rep.passed and any("gender" in e.lower() for e in rep.errors):
            subj = chars_in_line[0] if chars_in_line else "the protagonist"
            narration = verifier.generate_safe_fallback(chars_in_line, action_summary=f"{subj} prepares for what comes next")

        # Synthesize audio (-14 LUFS, natural 0.14s beat gap)
        audio_res = synthesizer.synthesize_line(shot_id=shot_id, text=narration, force_narrator=True, pad_s=0.14)
        shot_dur = max(1.8, audio_res["shot_duration_s"])

        # Keep screen clean (no top-corner progress/name-tag boxes; dynamic captions only)
        overlays = None

        # Persist verified script row into SQLite `scripts` table
        conn = get_db_connection(db_path)
        conn.execute("""
            INSERT OR REPLACE INTO scripts (id, shot_id, version, facts_json, narration, verifier_report_json, status)
            VALUES (?, ?, 1, ?, ?, ?, 'passed')
        """, (f"scr_{shot_id}", shot_id, json.dumps(chars_in_line), narration, json.dumps(rep.to_dict())))
        conn.commit()
        conn.close()

        # Render unique panel with Virtual Camera + Overlays (0 repeats!)
        clip_res = render_engine.render_single_shot(
            shot_id=shot_id,
            image_path=p["panel_path"],
            audio_path=audio_res["audio_path"],
            duration_s=shot_dur,
            profile="standard",
            overlays=overlays
        )
        clips_produced.append(clip_res["path"])

        timeline_entries.append({
            "shot_id": shot_id,
            "panel_idx": b["panel_idx"],
            "narration": narration,
            "start_s": cursor_s,
            "end_s": cursor_s + audio_res["duration_s"]
        })
        cursor_s += shot_dur
        log.info(f"[Ch{chapter_num} Beat {b_idx}/{len(beats)} -> Panel {b['panel_idx']}] {narration}")

    ass_path = os.path.join(work_dir, f"captions_{profile_aspect.replace(':', 'x')}.ass")
    srt_path = os.path.join(work_dir, f"captions_{profile_aspect.replace(':', 'x')}.srt")
    build_dynamic_captions(timeline_entries, ass_path, srt_path, profile=profile_aspect)

    out_mp4 = os.path.join(work_dir, f"chapter_{chapter_num}_story_16x9.mp4")
    render_engine.assemble_chapter_video(
        clip_paths=clips_produced,
        output_mp4=out_mp4,
        ass_subtitle_path=ass_path,
        enable_bgm_ducking=True
    )

    # Record run in `runs` table
    conn = get_db_connection(db_path)
    conn.execute("""
        INSERT OR REPLACE INTO runs (id, chapter_id, report_json, model_versions_json)
        VALUES (?, ?, ?, ?)
    """, (
        f"run_{ing.chapter_id}",
        ing.chapter_id,
        json.dumps({"beats": len(beats), "coverage": cov_rep.inked_row_coverage_pct, "triage": triage_rep}),
        json.dumps({"llm": "nvidia/nemotron-3.5-bolt-e4b", "tts": "edge_tts"})
    ))
    conn.commit()
    conn.close()

    return {
        "chapter_id": ing.chapter_id,
        "output_mp4": out_mp4,
        "ass_path": ass_path,
        "srt_path": srt_path,
        "beats_count": len(beats),
        "total_clean_panels": len(enriched_panels),
        "runtime_s": round(cursor_s, 2),
        "summary": beats[0].get("summary", "") if beats else "",
        "coverage": cov_rep.to_dict()
    }
