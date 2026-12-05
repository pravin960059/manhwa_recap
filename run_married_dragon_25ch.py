"""
End-to-End 25-Chapter Scraper + YouTube-Retention Story-First Hybrid 16:9 Recap Runner
for 'I Married the Dragon I Killed' (madarascans.net, Chapters 1-25).
"""

import os
import re
import gc
import json
import time
import shutil
import logging
from typing import List, Dict, Any

import requests
from bs4 import BeautifulSoup

from agents.unified_database import init_registry, get_db_connection
from agents.story_first_recap import build_story_first_chapter_video
from agents.render_engine import RenderEngine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("married_dragon_25ch")

SERIES = "MarriedDragonIKilled"
SLUG = "i-married-the-dragon-i-killed"
INPUT_BASE = "input/married_dragon_i_killed"
WORK_BASE = "workspace/married_dragon_25ch_16x9"
DB_PATH = os.path.join(WORK_BASE, "registry.db")


def scrape_madara_chapter_slug(slug: str, ch_num: int, out_dir: str, session: requests.Session) -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    existing = sorted(f for f in os.listdir(out_dir) if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")))
    if len(existing) >= 5:
        log.info(f"[Scrape Ch {ch_num}] Already on disk ({len(existing)} pages), skipping download.")
        return [os.path.join(out_dir, f) for f in existing]

    url = f"https://madarascans.net/{slug}-chapter-{ch_num}/"
    r = session.get(url, timeout=30)
    r.raise_for_status()

    img_urls = []
    # Prefer ts_reader.run({...}) JSON when present (Madarascans / MangaReader theme)
    m = re.search(r"ts_reader\.run\((\{.*?\})\)", r.text, re.S)
    if m:
        try:
            data = json.loads(m.group(1))
            for src_obj in data.get("sources", []):
                for u in src_obj.get("images", []):
                    u = str(u).strip()
                    if u and u not in img_urls:
                        img_urls.append(u)
                if img_urls:
                    break
        except Exception:
            pass

    if not img_urls:
        soup = BeautifulSoup(r.text, "html.parser")
        for img in soup.select("div.reading-content img, div#readerarea img, img.wp-manga-chapter-img"):
            src = (img.get("data-src") or img.get("data-lazy-src") or img.get("src") or "").strip()
            if not src or any(skip in src.lower() for skip in ("logo", "avatar", "icon", "loader", "spinner", "discord")):
                continue
            if src not in img_urls:
                img_urls.append(src)

    if not img_urls:
        raise RuntimeError(f"No chapter images found at {url}")

    saved = []
    headers = {"Referer": url}
    for idx, img_url in enumerate(img_urls, start=1):
        ext = os.path.splitext(img_url.split("?")[0])[1].lower() or ".webp"
        if ext not in (".jpg", ".jpeg", ".png", ".webp"):
            ext = ".webp"
        out_path = os.path.join(out_dir, f"page_{idx:04d}{ext}")
        resp = session.get(img_url, headers=headers, timeout=30)
        resp.raise_for_status()
        with open(out_path, "wb") as f:
            f.write(resp.content)
        saved.append(out_path)
        time.sleep(0.1)

    log.info(f"[Scrape Ch {ch_num}] Downloaded {len(saved)} pages from {url}")
    return saved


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
        "ferda": {
            "name": "Ferda",
            "gender": "male",
            "gender_status": "text_derived",
            "aliases": ["Ferda Rosnova"],
        },
        "valdrova": {
            "name": "Valdrova",
            "gender": "female",
            "gender_status": "text_derived",
            "aliases": ["Red Dragon", "Dragon"],
        },
        "ruri": {
            "name": "Ruri",
            "gender": "female",
            "gender_status": "text_derived",
            "aliases": ["Ruri Silverwind"],
        },
        "mori": {
            "name": "Mori",
            "gender": "female",
            "gender_status": "text_derived",
            "aliases": [],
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

    # Step 1: Scrape Chapters 1-25
    for ch in range(1, 26):
        scrape_madara_chapter_slug(SLUG, ch, os.path.join(INPUT_BASE, f"chapter_{ch}"), session)

    prior_summary = ""
    chapter_videos: List[str] = []
    results: List[Dict[str, Any]] = []
    total_runtime_s = 0.0

    for ch in range(1, 26):
        src_dir = os.path.join(INPUT_BASE, f"chapter_{ch}")
        wk_dir = os.path.join(WORK_BASE, f"chapter_{ch}")
        expected_mp4 = os.path.join(wk_dir, f"chapter_{ch}_story_16x9.mp4")

        if os.path.exists(expected_mp4) and os.path.getsize(expected_mp4) > 50000:
            log.info(f"=== Chapter {ch}/25 already rendered ({expected_mp4}); skipping ===")
            chapter_videos.append(expected_mp4)
            continue

        log.info(f"=== Building Story-First Hybrid 16:9 Video for Chapter {ch}/25 (target ~25 beats) ===")
        res = build_story_first_chapter_video(
            series=SERIES,
            chapter_num=ch,
            source_dir=src_dir,
            work_dir=wk_dir,
            db_path=DB_PATH,
            known_chars=known_chars,
            prior_summary=prior_summary,
            target_beats=25,
            profile_aspect="16:9",
            fps=30,
        )
        results.append(res)
        chapter_videos.append(res["output_mp4"])
        total_runtime_s += float(res.get("runtime_s", 0.0))
        prior_summary = f"{prior_summary} Ch{ch}: {res.get('summary', '')}".strip()[-1200:]
        log.info(f"[Cumulative Runtime after Ch {ch}/25]: {total_runtime_s/60.0:.2f} min")

        for sub in ("working_pages", "panels", "clips", "audio"):
            sub_path = os.path.join(wk_dir, sub)
            if os.path.isdir(sub_path):
                shutil.rmtree(sub_path, ignore_errors=True)
        gc.collect()

    combined_mp4 = os.path.join(WORK_BASE, "married_dragon_i_killed_ch1_to_25_16x9.mp4")
    assembler = RenderEngine(db_path=DB_PATH, clips_dir=WORK_BASE, out_w=1920, out_h=1080, fps=30)
    assembler.assemble_chapter_video(chapter_videos, combined_mp4)

    with open(os.path.join(WORK_BASE, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    print(f"\nALL 25 CHAPTERS COMPLETE! Combined 16:9 Recap: {combined_mp4} ({total_runtime_s/60.0:.2f} min)")


if __name__ == "__main__":
    main()
