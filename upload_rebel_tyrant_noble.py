"""Direct Public YouTube Upload for The Rebel of the Tyrant Noble Family (Ch 1-20) — Verified Plot SEO Package."""
import os
import re
import json
import subprocess
import youtube_uploader as yu

WORK_BASE = r"D:\manhwa_recap_work\rebel_tyrant_noble_20ch_16x9"
VIDEO_PATH = os.path.join(WORK_BASE, "rebel_tyrant_noble_ch1_to_20_16x9.mp4")
THUMB_PATH = os.path.join(WORK_BASE, "thumbnails", "thumb_rebel_tyrant_noble.jpg")
SRT_OUT = os.path.join(WORK_BASE, "combined_captions.srt")
PLAYLIST_ID = "PLXwCSZmV2tKc"

TITLE = "His Own Father Stole His 7 Wings & Left Him to Die—Now He's Back to Destroy His Clan [1-20]"

DESCRIPTION = """Betrayed by his own father, Duke Roderick, and left to freeze to death in a blizzard, "wingless" swordsman Ash learns a brutal truth in his final moments—the legendary Seven Wings were stolen from him at birth. Given a second chance as an infant, he escapes the Main House, gets adopted into Viscount Highfreed's branch family as Aster, and keeps his Seven Wings intact.

Watch the full recap of The Rebel of the Tyrant Noble Family (Chapters 1–20) as Aster masters the magic-eating Demon Sword Gram, humiliates the Main House heirs, crushes an immortal undead in the Elders' trial, and declares open war on House Elmheim at the Drasil Kingdom Knight Academy.

📌 CHAPTERS
0:00 – Cold Open
0:20 – Betrayed by Duke Roderick & Left to Die (Ch. 1)
2:13 – Reborn as a Baby & Escaping the Main House
4:29 – 10 Years Later: The Sword Dance Festival
8:07 – Branch House vs. Main House: Crushing Daris
12:31 – Offered the Heirship & Demon Sword Gram
17:45 – Duel With Sister Kudo & Awakening the Seven Wings
23:58 – Summoned by the Main House Elders
27:41 – The Seven Wings Reveal & Underground Undead Trial
36:26 – 4 Years Later: Drasil Knight Academy Exam
39:03 – First Exam: Surviving the Arrow Tower
40:54 – Second Exam: Breaking House Elmheim's Camp Battle
46:39 – Declaring War on Elmheim & the Three-Team Loophole
51:42 – Exam Results & Entering the Knight Academy
54:43 – Tyrant Siblings Julius & Lilianne's "Welcome Party"

==========================
🔗 BINGE MORE ON MANHWA STAR
📺 Full Manhwa Recaps Playlist: https://www.youtube.com/playlist?list=PLXwCSZmV2tKc
🔥 Watch RE:START [1-19]: https://youtu.be/NWh67rjdjZs
🔥 Watch Forced to Marry a Dragon [1-25]: https://www.youtube.com/watch?v=Tkiov3BYNyc

Subscribe to Manhwa Star and turn on notifications for Part 2 (Chapters 21+)!

#ManhwaRecap #TheRebelOfTheTyrantNobleFamily #RegressionManhwa #RevengeManhwa #OverpoweredMC"""

TAGS = [
    "the rebel of the tyrant noble family",
    "the rebel of the tyrant noble family manhwa recap",
    "rebel of the tyrant noble family chapters 1-20",
    "manhwa recap",
    "full manhwa recap",
    "regression manhwa recap",
    "revenge manhwa recap",
    "overpowered mc manhwa",
    "noble family manhwa",
    "betrayed by family manhwa",
    "fantasy action manhwa recap",
    "house elmheim",
    "aster seven wings",
    "manhwa explained",
    "manhwa star",
]

PINNED_COMMENT = """Aster really outplayed the entire Knight Academy exam by turning a 1-winner test into a 3-team alliance—and now Julius and Lilianne are waiting for him with Iron Shackles 💀

Who do you want to see Aster humble first in Part 2?
1. Julius & Lilianne at the Academy
2. Duke Roderick himself
3. The Main House Elders

Drop your pick below and subscribe so you don't miss Chapters 21+!"""

COLD_OPEN_LINES = [
    ("hook_scene_01.mp4", "Betrayed by his own father, Duke Roderick, and left to freeze to death in a blizzard."),
    ("hook_scene_02.mp4", "Wingless swordsman Ash learns the brutal truth: his father stole his legendary Seven Wings at birth."),
    ("hook_scene_03.mp4", "Given a second chance as an infant, he escapes the Main House and is adopted as Aster."),
    ("hook_scene_04.mp4", "Now, with the Demon Sword Gram and his Seven Wings intact, he is back to destroy House Elmheim."),
]


def _dur(path: str) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path]
    )
    return float(json.loads(out)["format"]["duration"])


def _parse_srt_ts(ts: str) -> float:
    h, m, rest = ts.strip().split(":")
    s, ms = rest.replace(".", ",").split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def _fmt_srt_ts(sec: float) -> str:
    ms_total = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms_total, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_captions():
    cta_dir = os.path.join(WORK_BASE, "cta")
    offset = 0.0
    entries = []
    idx = 1

    # Cold open lines starting at 00:00:00
    for name, line in COLD_OPEN_LINES:
        p = os.path.join(cta_dir, name)
        if os.path.exists(p):
            d = _dur(p)
            entries.append(f"{idx}\n{_fmt_srt_ts(offset)} --> {_fmt_srt_ts(offset + d - 0.05)}\n{line}\n")
            idx += 1
            offset += d

    intro_p = os.path.join(cta_dir, "channel_intro_sting.mp4")
    if os.path.exists(intro_p):
        offset += _dur(intro_p)

    for ch in range(1, 21):
        ch_mp4 = os.path.join(WORK_BASE, f"chapter_{ch}", f"chapter_{ch}_story_16x9.mp4")
        ch_srt = os.path.join(WORK_BASE, f"chapter_{ch}", "captions_16x9.srt")
        if os.path.exists(ch_srt):
            with open(ch_srt, "r", encoding="utf-8", errors="ignore") as f:
                blocks = re.split(r"\r?\n\r?\n+", f.read().strip())
            for b in blocks:
                lines = b.splitlines()
                if len(lines) >= 3 and "-->" in lines[1]:
                    a, z = lines[1].split("-->")
                    t0 = _parse_srt_ts(a) + offset
                    t1 = _parse_srt_ts(z) + offset
                    txt = "\n".join(lines[2:]).strip()
                    if txt:
                        entries.append(f"{idx}\n{_fmt_srt_ts(t0)} --> {_fmt_srt_ts(t1)}\n{txt}\n")
                        idx += 1
        offset += _dur(ch_mp4)
        if ch == 10:
            mid_p = os.path.join(cta_dir, "cta_midroll_rebel.mp4")
            if os.path.exists(mid_p):
                offset += _dur(mid_p)

    with open(SRT_OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(entries))
    return SRT_OUT


if __name__ == "__main__":
    assert len(TITLE) <= 100, f"Title too long: {len(TITLE)}"
    assert sum(len(t) for t in TAGS) < 480, "Tags too long"
    srt_path = build_captions()
    yt = yu.authenticate_youtube()

    vid = yu.upload_video(yt, VIDEO_PATH, TITLE, DESCRIPTION, tags=TAGS, privacy="public")
    if os.path.exists(THUMB_PATH):
        yu.upload_thumbnail(yt, vid, THUMB_PATH)
    try:
        yu.upload_caption(yt, vid, srt_path)
    except Exception as e:
        print("Caption upload note:", e)
    try:
        yt.playlistItems().insert(
            part="snippet",
            body={"snippet": {"playlistId": PLAYLIST_ID, "resourceId": {"kind": "youtube#video", "videoId": vid}}},
        ).execute()
        print("Added to playlist:", PLAYLIST_ID)
    except Exception as e:
        print("Playlist note:", e)
    try:
        yt.commentThreads().insert(
            part="snippet",
            body={"snippet": {"videoId": vid, "topLevelComment": {"snippet": {"textOriginal": PINNED_COMMENT}}}},
        ).execute()
        print("Posted engagement comment on", vid)
    except Exception as e:
        print("Comment note:", e)
    print(f"DONE! Direct Public URL: https://www.youtube.com/watch?v={vid}")
