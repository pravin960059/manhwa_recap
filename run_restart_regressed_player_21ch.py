"""
End-to-End 21-Chapter Scraper + Professional High-Retention Recap Runner
for 'RE:START: The Strongest Legend of the Regressed Player' (madarascans.net, Ch. 1-21).

Includes:
1. Dynamic 4-scene ~16-20s Cold-Open Hook (changing scenes every ~4s, NO top-left badge).
2. 2.5s 'Manhwa Star' Branded Channel Intro Sting.
3. Natural +7% en-US-AndrewNeural (-2Hz, silence-trimmed, compressed, 140ms beat gaps).
4. Mid-Roll Subscribe/Like CTA (after Ch. 10) + Outro Subscribe CTA (after Ch. 21).
"""

import os
import gc
import json
import shutil
import logging
import subprocess
from typing import List, Dict, Any

import requests

from agents.unified_database import init_registry, get_db_connection
from agents.story_first_recap import build_story_first_chapter_video
from agents.render_engine import RenderEngine
from agents.cta_generator import (
    build_dynamic_hook_sequence,
    build_channel_intro_sting,
    build_cta_clip,
)
from run_married_dragon_25ch import scrape_madara_chapter_slug

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("restart_21ch")

SERIES = "RestartRegressedPlayer"
SLUG = "restart-the-strongest-legend-of-the-regressed-player"
INPUT_BASE = r"D:\manhwa_recap_work\input\restart_regressed_player"
WORK_BASE = r"D:\manhwa_recap_work\restart_regressed_player_21ch_16x9"
DB_PATH = os.path.join(WORK_BASE, "registry.db")
AVATAR_PATH = r"workspace\manhwa_star_avatar_800x800.png"


def _extract_frame(video_path: str, ts_sec: float, out_png: str) -> str:
    subprocess.run(
        ["ffmpeg", "-y", "-ss", str(ts_sec), "-i", video_path, "-vframes", "1", out_png, "-loglevel", "error"],
        check=True,
    )
    return out_png


def main():
    os.makedirs(INPUT_BASE, exist_ok=True)
    os.makedirs(WORK_BASE, exist_ok=True)
    init_registry(db_path=DB_PATH)

    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    })

    known_chars = {
        "shin": {
            "name": "Shin Hagiri",
            "gender": "male",
            "gender_status": "text_derived",
            "aliases": ["Shin", "Hagiri"],
        },
    }
    conn = get_db_connection(DB_PATH)
    for k, info in known_chars.items():
        conn.execute("""
            INSERT OR REPLACE INTO characters (id, series, name, aliases_json, gender, gender_status, state)
            VALUES (?, ?, ?, ?, ?, ?, 'confirmed')
        """, (f"char_{k}", SERIES, info["name"], json.dumps(info["aliases"]), info["gender"], info["gender_status"]))
    conn.commit()
    conn.close()

    # Step 1: Scrape Chapters 1-19 (Ch 20+ are empty placeholder pages)
    for ch in range(1, 20):
        scrape_madara_chapter_slug(SLUG, ch, os.path.join(INPUT_BASE, f"chapter_{ch}"), session)

    prior_summary = ""
    chapter_videos: List[str] = []
    results: List[Dict[str, Any]] = []
    total_runtime_s = 0.0

    for ch in range(1, 20):
        src_dir = os.path.join(INPUT_BASE, f"chapter_{ch}")
        wk_dir = os.path.join(WORK_BASE, f"chapter_{ch}")
        expected_mp4 = os.path.join(wk_dir, f"chapter_{ch}_story_16x9.mp4")

        if os.path.exists(expected_mp4) and os.path.getsize(expected_mp4) > 50000:
            log.info(f"=== Chapter {ch}/19 already rendered ({expected_mp4}); skipping ===")
            chapter_videos.append(expected_mp4)
            continue

        log.info(f"=== Building Story-First Hybrid 16:9 Video for Chapter {ch}/19 (target ~24 beats) ===")
        res = build_story_first_chapter_video(
            series=SERIES,
            chapter_num=ch,
            source_dir=src_dir,
            work_dir=wk_dir,
            db_path=DB_PATH,
            known_chars=known_chars,
            prior_summary=prior_summary,
            target_beats=24,
            profile_aspect="16:9",
            fps=30,
        )
        results.append(res)
        chapter_videos.append(res["output_mp4"])
        total_runtime_s += float(res.get("runtime_s", 0.0))
        prior_summary = f"{prior_summary} Ch{ch}: {res.get('summary', '')}".strip()[-1200:]
        log.info(f"[Cumulative Runtime after Ch {ch}/21]: {total_runtime_s/60.0:.2f} min")

        for sub in ("working_pages", "panels", "clips", "audio"):
            sub_path = os.path.join(wk_dir, sub)
            if os.path.isdir(sub_path):
                shutil.rmtree(sub_path, ignore_errors=True)
        gc.collect()

    # Step 2: Multi-scene Dynamic Cold-Open Hook (1st ~16-20s, NO top-left badge)
    cta_dir = os.path.join(WORK_BASE, "cta")
    os.makedirs(cta_dir, exist_ok=True)
    hook_frames = [
        _extract_frame(chapter_videos[0], 15, os.path.join(cta_dir, "hk1.png")),
        _extract_frame(chapter_videos[0], 45, os.path.join(cta_dir, "hk2.png")),
        _extract_frame(chapter_videos[9], 30, os.path.join(cta_dir, "hk3.png")),
        _extract_frame(chapter_videos[18], 30, os.path.join(cta_dir, "hk4.png")),
    ]
    hook_scenes = [
        (hook_frames[0], "He was the undisputed number-one assassin in the world's deadliest VR game."),
        (hook_frames[1], "So his rival guild leaders didn't beat him in-game—they had him murdered in real life."),
        (hook_frames[2], "Instead of dying, Shin woke up five years in the past on launch day."),
        (hook_frames[3], "With every hidden exploit memorized, his ruthless revenge begins right now."),
    ]
    hook_clips = build_dynamic_hook_sequence(hook_scenes, cta_dir, DB_PATH)

    # Step 3: 2.5s Branded Channel Intro Sting
    intro_sting = build_channel_intro_sting(
        channel_name="Manhwa Star",
        tagline="Story-First Manhwa Recaps",
        work_dir=cta_dir,
        db_path=DB_PATH,
        avatar_path=AVATAR_PATH,
    )

    # Step 4: Mid-Roll & Outro Subscribe CTAs
    mid_cta = build_cta_clip(
        shot_id="cta_midroll_restart",
        narration="If you're enjoying Shin's revenge run so far, hit subscribe and drop a like so you don't miss what comes next.",
        card_title="ENJOYING THE STORY?",
        card_subtitle="Drop a Like & Subscribe so you never miss the next chapter!",
        badge_text="SUBSCRIBE & LIKE",
        work_dir=cta_dir,
        db_path=DB_PATH,
    )
    outro_cta = build_cta_clip(
        shot_id="cta_outro_restart",
        narration="That's where Chapter 19 leaves us. Subscribe and turn on notifications for Part 2!",
        card_title="TO BE CONTINUED...",
        card_subtitle="Subscribe & turn on notifications for Part 2!",
        badge_text="SUBSCRIBE FOR MORE",
        work_dir=cta_dir,
        db_path=DB_PATH,
    )

    final_clips = list(hook_clips) + [intro_sting]
    for idx_ch, cp in enumerate(chapter_videos, start=1):
        final_clips.append(cp)
        if idx_ch == 10:
            final_clips.append(mid_cta)
    final_clips.append(outro_cta)

    combined_mp4 = os.path.join(WORK_BASE, "restart_regressed_player_ch1_to_19_16x9.mp4")
    assembler = RenderEngine(db_path=DB_PATH, clips_dir=WORK_BASE, out_w=1920, out_h=1080, fps=30)
    assembler.assemble_chapter_video(final_clips, combined_mp4)

    with open(os.path.join(WORK_BASE, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    print(f"\nALL 19 CHAPTERS COMPLETE! Combined 16:9 Recap: {combined_mp4}")


if __name__ == "__main__":
    main()
