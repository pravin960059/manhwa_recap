"""
End-to-End 20-Chapter Scraper + High-Retention Recap Runner
for 'The Rebel of the Tyrant Noble Family' (elftoon.net, Ch. 1-20).

Includes:
1. Dynamic 4-scene ~16-20s Cold-Open Hook (real panels, NO thumbnail, NO top-left badge).
2. 2.5s 'Manhwa Star' Branded Channel Intro Sting.
3. Natural +7% en-US-AndrewNeural (-2Hz, silence-trimmed, compressed, 140ms beat gaps).
4. Mid-Roll Subscribe/Like CTA (after Ch. 10) + Outro Subscribe CTA (after Ch. 20).
"""

import os
import re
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("rebel_tyrant_20ch")

SERIES = "RebelTyrantNoble"
BASE_URL = "https://elftoon.net"
SERIES_SLUG = "the-rebel-of-the-tyrant-noble-family"
INPUT_BASE = r"D:\manhwa_recap_work\input\rebel_tyrant_noble"
WORK_BASE = r"D:\manhwa_recap_work\rebel_tyrant_noble_20ch_16x9"
DB_PATH = os.path.join(WORK_BASE, "registry.db")
AVATAR_PATH = r"workspace\manhwa_star_avatar_800x800.png"


def scrape_elftoon_chapter(ch_num: int, out_dir: str, session: requests.Session) -> int:
    os.makedirs(out_dir, exist_ok=True)
    existing = [f for f in os.listdir(out_dir) if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))]
    if len(existing) >= 5:
        log.info(f"[Scrape Ch {ch_num}] Already on disk ({len(existing)} pages), skipping download.")
        return len(existing)

    url = f"{BASE_URL}/series/comic/{SERIES_SLUG}/chapter/{ch_num}"
    r = session.get(url, timeout=25)
    r.raise_for_status()
    paths = re.findall(
        rf"/uploads/series/{SERIES_SLUG}/[^/\"'\\\s]+/p\d+[^\"'\\\s]*\.(?:webp|jpg|jpeg|png)",
        r.text,
        re.I,
    )
    seen = set()
    uniq = [p for p in paths if not (p in seen or seen.add(p))]
    if not uniq:
        raise RuntimeError(f"No chapter pages found at {url}")

    saved = 0
    for idx, rel in enumerate(uniq, start=1):
        img_url = f"{BASE_URL}{rel}"
        ext = os.path.splitext(rel)[1].lower() or ".webp"
        dst = os.path.join(out_dir, f"page_{idx:03d}{ext}")
        ir = session.get(img_url, timeout=25)
        ir.raise_for_status()
        with open(dst, "wb") as f:
            f.write(ir.content)
        saved += 1
    log.info(f"[Scrape Ch {ch_num}] Downloaded {saved} pages from {url}")
    return saved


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

    known_chars = {}
    prior_summary = ""
    chapter_videos: List[str] = []
    results: List[Dict[str, Any]] = []
    total_runtime_s = 0.0

    # Step 1: Scrape Chapters 1-20
    for ch in range(1, 21):
        scrape_elftoon_chapter(ch, os.path.join(INPUT_BASE, f"chapter_{ch}"), session)

    # Step 2: Render Chapters 1-20
    for ch in range(1, 21):
        src_dir = os.path.join(INPUT_BASE, f"chapter_{ch}")
        wk_dir = os.path.join(WORK_BASE, f"chapter_{ch}")
        expected_mp4 = os.path.join(wk_dir, f"chapter_{ch}_story_16x9.mp4")

        if os.path.exists(expected_mp4) and os.path.getsize(expected_mp4) > 50000:
            log.info(f"=== Chapter {ch}/20 already rendered ({expected_mp4}); skipping ===")
            chapter_videos.append(expected_mp4)
            continue

        log.info(f"=== Building Story-First Hybrid 16:9 Video for Chapter {ch}/20 (target ~24 beats) ===")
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
        log.info(f"[Cumulative Runtime after Ch {ch}/20]: {total_runtime_s/60.0:.2f} min")

        for sub in ("working_pages", "panels", "clips", "audio"):
            sub_path = os.path.join(wk_dir, sub)
            if os.path.isdir(sub_path):
                shutil.rmtree(sub_path, ignore_errors=True)
        gc.collect()

    # Step 3: Dynamic 4-scene Cold-Open Hook (clean raw panels, NO double captions, NO top-left badge)
    cta_dir = os.path.join(WORK_BASE, "cta")
    os.makedirs(cta_dir, exist_ok=True)
    hook_scenes = [
        (os.path.join(cta_dir, "raw_ch1_p2.png"), "Betrayed by his own father, Duke Roderick, and left to freeze to death in a blizzard."),
        (os.path.join(cta_dir, "face_ash_ch1_1.png"), "Wingless swordsman Ash learns the brutal truth: his father stole his legendary Seven Wings at birth."),
        (os.path.join(cta_dir, "dark_vivid_2.png"), "Given a second chance as an infant, he escapes the Main House and is adopted as Aster."),
        (os.path.join(cta_dir, "dark_vivid_0.png"), "Now, with the Demon Sword Gram and his Seven Wings intact, he is back to destroy House Elmheim."),
    ]
    hook_clips = build_dynamic_hook_sequence(hook_scenes, cta_dir, DB_PATH)

    # Step 4: 2.5s Branded Channel Intro Sting
    intro_sting = build_channel_intro_sting(
        channel_name="Manhwa Star",
        tagline="Story-First Manhwa Recaps",
        work_dir=cta_dir,
        db_path=DB_PATH,
        avatar_path=AVATAR_PATH,
    )

    # Step 5: Mid-Roll & Outro Subscribe CTAs
    mid_cta = build_cta_clip(
        shot_id="cta_midroll_rebel",
        narration="If you're enjoying this revenge story so far, hit subscribe and drop a like so you don't miss Part 2.",
        card_title="ENJOYING THE STORY?",
        card_subtitle="Drop a Like & Subscribe so you never miss the next chapter!",
        badge_text="SUBSCRIBE & LIKE",
        work_dir=cta_dir,
        db_path=DB_PATH,
    )
    outro_cta = build_cta_clip(
        shot_id="cta_outro_rebel",
        narration="That's where Chapter 20 leaves us. Subscribe and turn on notifications for Part 2!",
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

    combined_mp4 = os.path.join(WORK_BASE, "rebel_tyrant_noble_ch1_to_20_16x9.mp4")
    assembler = RenderEngine(db_path=DB_PATH, clips_dir=WORK_BASE, out_w=1920, out_h=1080, fps=30)
    assembler.assemble_chapter_video(final_clips, combined_mp4)

    with open(os.path.join(WORK_BASE, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    print(f"\nALL 20 CHAPTERS COMPLETE! Combined 16:9 Recap: {combined_mp4}")


if __name__ == "__main__":
    main()
