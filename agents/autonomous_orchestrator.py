"""
Unified Per-Shot Autonomous Orchestrator for Manhwa Recap Pipeline.
Implements Section 10 of the Page Coverage and Screen Content Plan (Nov 25, 2026).

Executes the complete end-to-end stage order on top of StageRunner:
1. Import (Drop-folder / CBZ / PDF) -> Page Ledger
2. Page Triage (5 signals, recall-first, boilerplate bank)
3. Stitch Story Pages & Slice with 100% Inked-Row Coverage Gate
4. Perception (OCR + Subject detections into SQLite)
5. Identity (Evidence fusion + Gender locking)
6. Story (Two-pass Facts -> Narration -> ScriptVerifier)
7. Audio (VoiceRegistry + PronunciationLexicon + Loudnorm -14 LUFS)
8. Director (Importance scoring + Layout 9:16/16:9 + Safe Overlays)
9. Render Clips (Sub-pixel Virtual Camera + Smoothness Gate + Overlays)
10. Assemble & Dynamic Captions (.ass + .srt + FFmpeg concat)
11. Chain Count Verification & Publish Risk Gate
"""

import os
import json
import logging
from typing import Dict, Any, List, Optional

from agents.unified_database import init_registry, get_db_connection, DEFAULT_DB_PATH
from agents.stage_runner import StageRunner
from agents.ingest_engine import ChapterIngester
from agents.page_triage import PageTriager
from agents.strip_coverage import stitch_story_pages, slice_strip_with_coverage
from agents.script_verifier import ScriptVerifier
from agents.story_engine import StoryGraph, TwoPassScriptEngine
from agents.audio_engine import AudioSynthesizer, PronunciationLexicon
from agents.layout_caption_engine import (
    Rect,
    compute_shot_importance,
    select_layout,
    place_overlays_safely,
    build_dynamic_captions
)
from agents.render_engine import RenderEngine
from agents.review_manager import ReviewManager

log = logging.getLogger("autonomous_orchestrator")


class AutonomousOrchestrator:
    """
    Replaces legacy agent1-agent5 loop with one StageRunner-backed orchestrator
    that processes every shot in the chapter and enforces coverage + chain gates.
    """
    def __init__(
        self,
        db_path: str = DEFAULT_DB_PATH,
        profile_aspect: str = "9:16",
        fps: int = 30
    ):
        self.db_path = db_path
        init_registry(db_path=db_path)
        self.profile_aspect = profile_aspect
        self.out_w, self.out_h = (1080, 1920) if profile_aspect == "9:16" else (1920, 1080)
        self.fps = fps

        self.runner = StageRunner(db_path=db_path)
        self.ingester = ChapterIngester(db_path=db_path)
        self.triager = PageTriager(db_path=db_path, use_ocr=True)
        self.review_mgr = ReviewManager(db_path=db_path)
        self.story_graph = StoryGraph(db_path=db_path)

    def _load_known_characters(self, series: str) -> Dict[str, Dict[str, Any]]:
        conn = get_db_connection(self.db_path)
        rows = conn.execute(
            "SELECT id, name, aliases_json, gender, gender_status FROM characters WHERE series = ?",
            (series,)
        ).fetchall()
        conn.close()
        known = {}
        for r in rows:
            known[r["name"].lower()] = {
                "name": r["name"],
                "gender": r["gender"],
                "gender_status": r["gender_status"],
                "aliases": json.loads(r["aliases_json"]) if r["aliases_json"] else []
            }
        return known

    def run_chapter(
        self,
        series: str,
        chapter_number: int,
        source_path: str,
        chapter_work_dir: str,
        expected_pages: Optional[int] = None,
        allow_incomplete: bool = True,
        max_shots: Optional[int] = None,
        ocr_overrides: Optional[Dict[int, str]] = None,
        narration_generator: Optional[Any] = None,
        burn_captions: bool = True,
        show_corner_overlays: bool = False
    ) -> Dict[str, Any]:
        """
        Executes the full 11-stage autonomous pipeline for a chapter.
        """
        chapter_id = f"{series}_ch{chapter_number}"
        panels_dir = os.path.join(chapter_work_dir, "panels")
        audio_dir = os.path.join(chapter_work_dir, "audio")
        clips_dir = os.path.join(chapter_work_dir, "clips")
        os.makedirs(panels_dir, exist_ok=True)
        os.makedirs(audio_dir, exist_ok=True)
        os.makedirs(clips_dir, exist_ok=True)

        # Stage 1: Import + Page Ledger
        ingest_res = self.ingester.ingest(
            series=series,
            chapter_number=chapter_number,
            source_path=source_path,
            working_dir=chapter_work_dir,
            expected_pages=expected_pages,
            allow_incomplete=allow_incomplete
        )

        # Stage 2: 5-Signal Page Triage
        triage_rep = self.triager.triage_chapter(chapter_id, ocr_overrides=ocr_overrides)
        conn = get_db_connection(self.db_path)
        story_pages = [
            dict(r) for r in conn.execute(
                "SELECT * FROM pages WHERE chapter_id = ? AND kind IN ('story', 'unknown') ORDER BY idx ASC",
                (chapter_id,)
            ).fetchall()
        ]
        skipped_pages = [
            dict(r) for r in conn.execute(
                "SELECT idx, kind, reason, path FROM pages WHERE chapter_id = ? AND kind NOT IN ('story', 'unknown') ORDER BY idx ASC",
                (chapter_id,)
            ).fetchall()
        ]
        conn.close()

        if not story_pages:
            raise RuntimeError(f"No story pages remained after triage for {chapter_id}")

        # Stage 3 & 4: Stitch Story Pages + Slice with 100% Inked-Row Coverage Gate
        stitched_bgr, spans, protected_boundaries = stitch_story_pages(story_pages)
        shot_records, cov_report = slice_strip_with_coverage(
            stitched_bgr=stitched_bgr,
            spans=spans,
            protected_boundaries=protected_boundaries,
            output_panels_dir=panels_dir,
            chapter_id=chapter_id,
            detect_subjects=True
        )
        cov_report.total_pages = triage_rep["total_pages"]
        cov_report.kept_pages = triage_rep["kept"] + triage_rep["review"]
        cov_report.skipped_pages = triage_rep["skipped"]
        cov_report.review_pages = triage_rep["review"]
        cov_report.skipped_page_details = skipped_pages

        if not cov_report.passed:
            raise RuntimeError(
                f"Coverage gate failed for {chapter_id}: {cov_report.inked_row_coverage_pct}% < 100%"
            )

        # Recap planner compression vs full-shot execution
        left_out_shots = []
        if max_shots and len(shot_records) > max_shots:
            left_out_shots = shot_records[max_shots:]
            shot_records = shot_records[:max_shots]
            cov_report.shots_selected = len(shot_records)
            cov_report.panels_left_out = len(left_out_shots)
            cov_report.left_out_reasons = [
                {"shot_id": s["shot_id"], "reason": "recap_time_budget"} for s in left_out_shots
            ]

        # Persist shots & subject detections to SQLite
        conn = get_db_connection(self.db_path)
        conn.execute("DELETE FROM shots WHERE chapter_id = ?", (chapter_id,))
        for s in shot_records:
            conn.execute("""
                INSERT INTO shots
                (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h, merged_from, page_first, page_last, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'valid')
            """, (
                s["shot_id"], chapter_id, s["idx"], s["crop_x"], s["crop_y"],
                s["crop_w"], s["crop_h"], json.dumps(s["merged_from"]),
                s["page_first"], s["page_last"]
            ))
            for d_idx, subj in enumerate(s.get("subjects", [])):
                det_id = f"{s['shot_id']}_det_{d_idx:03d}"
                kind = subj.kind if subj.kind in ("character", "text", "panel", "face", "body") else "character"
                conn.execute("""
                    INSERT OR REPLACE INTO detections (id, shot_id, kind, x, y, w, h, conf)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (det_id, s["shot_id"], kind, subj.x, subj.y, subj.w, subj.h, float(subj.conf)))
        conn.commit()
        conn.close()

        # Stage 5, 6, 7, 8, 9: Per-Shot Story -> Audio -> Director -> Render
        known_chars = self._load_known_characters(series)
        verifier = ScriptVerifier(known_characters=known_chars, max_words_per_second=2.8)
        script_engine = TwoPassScriptEngine(verifier=verifier, story_graph=self.story_graph)
        synthesizer = AudioSynthesizer(db_path=self.db_path, output_dir=audio_dir, lexicon=PronunciationLexicon())
        render_engine = RenderEngine(
            db_path=self.db_path, clips_dir=clips_dir,
            out_w=self.out_w, out_h=self.out_h, fps=self.fps
        )

        ocr_reader = self.triager._get_ocr()
        total_shots = len(shot_records)
        scripts_produced = []
        audio_produced = []
        clips_produced = []
        timeline_entries = []
        cursor_s = 0.0

        for s in shot_records:
            shot_id = s["shot_id"]
            panel_path = s["panel_path"]

            # Extract OCR for this panel
            ocr_text = ""
            if ocr_reader is not None:
                try:
                    import cv2
                    p_img = cv2.imread(panel_path)
                    if p_img is not None:
                        res, _ = ocr_reader(p_img)
                        if res:
                            ocr_text = " ".join(str(item[1]) for item in res if len(item) >= 2)
                except Exception:
                    pass

            # Match known characters mentioned in OCR
            chars_present = [
                info["name"] for info in known_chars.values()
                if info["name"].lower() in ocr_text.lower()
            ]

            # Story Pass 1 & 2
            facts = script_engine.pass1_extract_facts(
                shot_id=shot_id,
                character_names=chars_present,
                ocr_text=ocr_text,
                visual_desc="The scene unfolds."
            )
            verified = script_engine.pass2_generate_narration(
                fact_sheet=facts,
                planned_duration_s=4.5,
                llm_generator=narration_generator
            )
            scripts_produced.append(verified.narration)

            # Audio Synthesis
            audio_res = synthesizer.synthesize_line(
                shot_id=shot_id,
                text=verified.narration,
                force_narrator=True
            )
            audio_produced.append(audio_res["audio_path"])
            shot_dur = max(1.2, audio_res["shot_duration_s"])

            # Director: Importance + Layout + Safe Overlays
            imp, treatment = compute_shot_importance(
                dialogue_count=len(facts.dialogue_lines),
                char_count=len(chars_present),
                panel_w=s["crop_w"],
                panel_h=s["crop_h"],
                ocr_word_count=len(ocr_text.split())
            )
            layout_dec = select_layout(
                panel_w=s["crop_w"],
                panel_h=s["crop_h"],
                profile=self.profile_aspect,
                treatment=treatment,
                importance=imp,
                has_dialogue_card=False
            )

            # Map subject boxes roughly into output frame for collision avoidance
            scale_x = self.out_w / max(s["crop_w"], 1)
            scale_y = self.out_h / max(s["crop_h"], 1)
            prot_rects = [
                Rect(
                    int((subj.x - s["crop_x"]) * scale_x),
                    int((subj.y - s["crop_y"]) * scale_y),
                    int(subj.w * scale_x),
                    int(subj.h * scale_y)
                )
                for subj in s.get("subjects", [])
            ]
            overlays = None
            if show_corner_overlays:
                ov_candidates = [("progress", f"Ch {chapter_number} | {s['idx']}/{total_shots}", 0.0, shot_dur)]
                if chars_present:
                    ov_candidates.append(("name_tag", chars_present[0], 0.2, min(2.2, shot_dur)))

                overlays = place_overlays_safely(
                    self.out_w, self.out_h, prot_rects, ov_candidates, profile=self.profile_aspect
                )

            # Update shot layout & importance in SQLite
            conn = get_db_connection(self.db_path)
            conn.execute(
                "UPDATE shots SET layout = ?, importance = ? WHERE id = ?",
                (layout_dec.layout, imp, shot_id)
            )
            conn.commit()
            conn.close()

            # Render Clip
            clip_res = render_engine.render_single_shot(
                shot_id=shot_id,
                image_path=panel_path,
                audio_path=audio_res["audio_path"],
                duration_s=shot_dur,
                profile="standard",
                overlays=overlays
            )
            clips_produced.append(clip_res["path"])

            timeline_entries.append({
                "shot_id": shot_id,
                "narration": verified.narration,
                "start_s": cursor_s,
                "end_s": cursor_s + audio_res["duration_s"]
            })
            cursor_s += shot_dur

        # Stage 11a: Chain Count Gate (shots == scripts == audio == clips)
        if not (len(shot_records) == len(scripts_produced) == len(audio_produced) == len(clips_produced)):
            raise RuntimeError(
                f"Chain count mismatch for {chapter_id}: "
                f"shots={len(shot_records)}, scripts={len(scripts_produced)}, "
                f"audio={len(audio_produced)}, clips={len(clips_produced)}"
            )

        # Stage 10: Dynamic Captions (.ass + .srt) + Video Assembly
        ass_path = os.path.join(chapter_work_dir, f"captions_{self.profile_aspect.replace(':', 'x')}.ass")
        srt_path = os.path.join(chapter_work_dir, f"captions_{self.profile_aspect.replace(':', 'x')}.srt")
        build_dynamic_captions(timeline_entries, ass_path, srt_path, profile=self.profile_aspect)

        out_mp4 = os.path.join(
            chapter_work_dir, f"chapter_{chapter_number}_{self.profile_aspect.replace(':', 'x')}_recap.mp4"
        )
        render_engine.assemble_chapter_video(
            clip_paths=clips_produced,
            output_mp4=out_mp4,
            ass_subtitle_path=ass_path if burn_captions else None
        )

        # Write coverage report JSON
        cov_json_path = os.path.join(chapter_work_dir, "coverage_report.json")
        with open(cov_json_path, "w", encoding="utf-8") as f:
            json.dump(cov_report.to_dict(), f, indent=2)

        # Stage 11b: Publish Risk Gate
        risk_report = self.review_mgr.compute_chapter_risk_score(chapter_id)

        return {
            "chapter_id": chapter_id,
            "profile": self.profile_aspect,
            "output_mp4": out_mp4,
            "ass_path": ass_path,
            "srt_path": srt_path,
            "coverage_report_path": cov_json_path,
            "coverage": cov_report.to_dict(),
            "risk": risk_report,
            "chain_counts": {
                "shots": len(shot_records),
                "scripts": len(scripts_produced),
                "audio": len(audio_produced),
                "clips": len(clips_produced)
            },
            "runtime_s": round(cursor_s, 2)
        }
