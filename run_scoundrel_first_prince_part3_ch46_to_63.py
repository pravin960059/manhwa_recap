"""
End-to-End Part 3 Scraper + YouTube-Retention Story-First Hybrid 16:9 Recap Runner
for 'I Became the Scoundrel First Prince' (madarascans.net, Chapters 46-63).
Stores working artifacts on D: to keep C: free.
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
log = logging.getLogger("scoundrel_part3")

SERIES = "ScoundrelFirstPrince"
SLUG = "i-became-the-scoundrel-first-prince"
INPUT_BASE = r"D:\manhwa_recap_work\input\scoundrel_first_prince"
WORK_BASE = r"D:\manhwa_recap_work\scoundrel_first_prince_part3_46_62_v2_16x9"
DB_PATH = os.path.join(WORK_BASE, "registry.db")
AVATAR_PATH = r"workspace\manhwa_star_avatar_800x800.png"


def _extract_frame(video_path: str, ts_sec: float, out_png: str) -> str:
    subprocess.run(
        ["ffmpeg", "-y", "-ss", str(ts_sec), "-i", video_path, "-vframes", "1", out_png, "-loglevel", "error"],
        check=True,
    )
    return out_png

PART2_ENDING_CONTEXT = (
    "Ch45: In a desperate battle alongside his uncle and Vice-Commander Quern Richtheim of the Black Lancers, "
    "Idrian's aura burned his years and despite their ferocious effort, they ultimately lost the battle."
)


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
        "first_prince": {
            "name": "Idrian",
            "gender": "male",
            "gender_status": "text_derived",
            "aliases": ["First Prince", "Prince", "Ian", "Idrian Leonberger"],
        },
        "adelia": {
            "name": "Adelia",
            "gender": "female",
            "gender_status": "text_derived",
            "aliases": ["Adelia Bayern"],
        },
        "gruhorn": {
            "name": "Gruhorn",
            "gender": "male",
            "gender_status": "text_derived",
            "aliases": ["Dragon Slayer Sword"],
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

    # Step 1: Scrape Chapters 46-62 (Ch 63 is an empty placeholder page with no images)
    for ch in range(46, 63):
        scrape_madara_chapter_slug(SLUG, ch, os.path.join(INPUT_BASE, f"chapter_{ch}"), session)

    prior_summary = PART2_ENDING_CONTEXT
    chapter_videos: List[str] = []
    results: List[Dict[str, Any]] = []
    total_runtime_s = 0.0

    for ch in range(46, 63):
        src_dir = os.path.join(INPUT_BASE, f"chapter_{ch}")
        wk_dir = os.path.join(WORK_BASE, f"chapter_{ch}")
        expected_mp4 = os.path.join(wk_dir, f"chapter_{ch}_story_16x9.mp4")

        if os.path.exists(expected_mp4) and os.path.getsize(expected_mp4) > 50000:
            log.info(f"=== Chapter {ch}/62 already rendered ({expected_mp4}); skipping ===")
            chapter_videos.append(expected_mp4)
            continue

        log.info(f"=== Building Part 3 Story-First Hybrid 16:9 Video for Chapter {ch}/62 (target ~26 beats) ===")
        res = build_story_first_chapter_video(
            series=SERIES,
            chapter_num=ch,
            source_dir=src_dir,
            work_dir=wk_dir,
            db_path=DB_PATH,
            known_chars=known_chars,
            prior_summary=prior_summary,
            target_beats=26,
            profile_aspect="16:9",
            fps=30,
        )
        results.append(res)
        chapter_videos.append(res["output_mp4"])
        total_runtime_s += float(res.get("runtime_s", 0.0))
        prior_summary = f"{prior_summary} Ch{ch}: {res.get('summary', '')}".strip()[-1200:]
        log.info(f"[Part 3 Cumulative Runtime after Ch {ch}/63]: {total_runtime_s/60.0:.2f} min")

        for sub in ("working_pages", "panels", "clips", "audio"):
            sub_path = os.path.join(wk_dir, sub)
            if os.path.isdir(sub_path):
                shutil.rmtree(sub_path, ignore_errors=True)
        gc.collect()

    # Step 2: Dynamic 4-scene Cold-Open Hook (real panels, NO thumbnail, NO top-left badge)
    cta_dir = os.path.join(WORK_BASE, "cta")
    os.makedirs(cta_dir, exist_ok=True)
    hook_frames = [
        _extract_frame(chapter_videos[0], 15, os.path.join(cta_dir, "hk1.png")),
        _extract_frame(chapter_videos[0], 45, os.path.join(cta_dir, "hk2.png")),
        _extract_frame(chapter_videos[8], 30, os.path.join(cta_dir, "hk3.png")),
        _extract_frame(chapter_videos[16], 30, os.path.join(cta_dir, "hk4.png")),
    ]
    hook_scenes = [
        (hook_frames[0], "After burning his own life force in the bloody northern war, First Prince Idrian barely escaped with his life."),
        (hook_frames[1], "Everyone thought the once-mocked lazy prince was finished for good."),
        (hook_frames[2], "Instead, the Dragon Slayer sword Gruhorn pushed him straight into a deadly royal conspiracy."),
        (hook_frames[3], "Now, the nobles who betrayed him are about to learn why they should never have let him survive."),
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
        shot_id="cta_midroll_part3",
        narration="If you're enjoying Idrian's rise so far, hit subscribe and drop a like so you don't miss what happens next.",
        card_title="ENJOYING THE STORY?",
        card_subtitle="Drop a Like & Subscribe so you never miss the next chapter!",
        badge_text="SUBSCRIBE & LIKE",
        work_dir=cta_dir,
        db_path=DB_PATH,
    )
    outro_cta = build_cta_clip(
        shot_id="cta_outro_part3",
        narration="That's where Chapter 62 leaves us. Subscribe and turn on notifications so you catch Part 4 the moment it drops!",
        card_title="TO BE CONTINUED...",
        card_subtitle="Subscribe & turn on notifications for Part 4!",
        badge_text="SUBSCRIBE FOR MORE",
        work_dir=cta_dir,
        db_path=DB_PATH,
    )

    final_clips = list(hook_clips) + [intro_sting]
    for idx_ch, cp in enumerate(chapter_videos, start=46):
        final_clips.append(cp)
        if idx_ch == 54:
            final_clips.append(mid_cta)
    final_clips.append(outro_cta)

    combined_mp4 = os.path.join(WORK_BASE, "scoundrel_first_prince_ch46_to_62_part3_16x9.mp4")
    assembler = RenderEngine(db_path=DB_PATH, clips_dir=WORK_BASE, out_w=1920, out_h=1080, fps=30)
    assembler.assemble_chapter_video(final_clips, combined_mp4)

    with open(os.path.join(WORK_BASE, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    print(f"\nPART 3 (CH 46-62) COMPLETE! Combined 16:9 Recap: {combined_mp4} ({total_runtime_s/60.0:.2f} min)")


if __name__ == "__main__":
    main()
