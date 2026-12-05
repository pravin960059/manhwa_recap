"""Direct public upload of RE:START Ch 1-19 with full youtube-seo-optimizer package, captions, playlist & Short cross-link."""
import os
import re
import json
import subprocess
import youtube_uploader as yu

WORK_BASE = r"D:\manhwa_recap_work\restart_regressed_player_21ch_16x9"
VIDEO_PATH = os.path.join(WORK_BASE, "restart_regressed_player_ch1_to_19_16x9.mp4")
THUMB_PATH = os.path.join(WORK_BASE, "thumbnails", "thumb_restart.jpg")
SRT_OUT = os.path.join(WORK_BASE, "combined_captions.srt")
PLAYLIST_ID = "PLXwCSZmV2tKc"
SHORT_ID = "ZDzRG5uuhVU"

TITLE = "RE:START Manhwa Recap: Murdered #1 Player Regresses 5 Years [1-19]"  # 66 chars

DESCRIPTION = """RE:START Manhwa Recap covering The Strongest Legend of the Regressed Player Chapters 1 to 19 in one full story! When the world's undisputed #1 VRMMO player is assassinated in real life by rival guild masters, he wakes up five years in the past on launch day with every hidden exploit memorized. If you love overpowered MC regression manhwa recaps with ruthless revenge, this 51-minute full recap is for you.

In Chapters 1–19 of this regression manhwa recap, you'll follow:
▶ Shin Hagiri restarting Sky Advent from day one with five years of future knowledge
▶ Unlocking hidden stats, luck exploits, and broken skills the developers never intended
▶ Rebuilding the Assassin Guild while rival leaders panic over who just returned
▶ Clearing the spider den depths and the brutal Spider Queen boss fight
▶ Dominating the livestream as the strongest regressed player begins his second legend

Also searched as "The Strongest Legend of the Regressed Player", "The Strongest Legend of the Returning Player", and "RE:START: The Regressed Player's Ultimate Legend". Every arc in this webtoon recap is paced for binge watching on Manhwa Star without filler.

Use the chapters below to jump to any section ↓

📌 CHAPTERS
0:00 – Cold Open: Murdered & Regressed 5 Years
0:16 – Ch. 1–3: Day One Luck & Exploits
11:02 – Ch. 4–6: Secret Deal & First Boss
18:08 – Ch. 7–9: Spider Den Depths
25:44 – Ch. 10: Spider Queen Boss Showdown
28:31 – Ch. 11–13: Victory & The Wish Dealer
36:15 – Ch. 14–16: Front Line Revenge Begins
43:39 – Ch. 17–19: Road to the Livestream

==========================
🔗 RESOURCES & LINKS
📺 Binge Full Manhwa Recaps Playlist: https://www.youtube.com/playlist?list=PLXwCSZmV2tKc
🔥 Watch Forced to Marry a Dragon [1-25]: https://www.youtube.com/watch?v=Tkiov3BYNyc
🔥 Watch Scoundrel First Prince [1-20]: https://www.youtube.com/watch?v=g7C5jJ9hDew

Subscribe to Manhwa Star and turn on notifications so you never miss Part 2 (Chapters 20+)! Drop a comment telling us your favorite exploit or fight from Chapters 1–19.

#ManhwaRecap #ReStartManhwa #RegressedPlayer #RegressionManhwa #RevengeManhwa #OverpoweredMC #ManhwaStar"""

TAGS = [
    "RE START manhwa recap",
    "manhwa recap",
    "webtoon recap",
    "regression manhwa",
    "anime recap",
    "The Strongest Legend of the Regressed Player",
    "The Strongest Legend of the Returning Player",
    "regression manhwa recap 2026",
    "overpowered mc manhwa recap",
    "vrmmo game manhwa recap",
    "revenge manhwa recap",
    "what is RE START manhwa",
    "best regression manhwa to read",
    "Manhwa Star",
    "Manhwa Star recaps",
    "manhwa recap 2026",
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


def build_combined_srt() -> str:
    cta_dir = os.path.join(WORK_BASE, "cta")
    offset = 0.0
    for name in ("hook_scene_01.mp4", "hook_scene_02.mp4", "hook_scene_03.mp4", "hook_scene_04.mp4", "channel_intro_sting.mp4"):
        p = os.path.join(cta_dir, name)
        if os.path.exists(p):
            offset += _dur(p)

    entries = []
    idx = 1
    for ch in range(1, 20):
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
            mid_p = os.path.join(cta_dir, "cta_midroll_restart.mp4")
            if os.path.exists(mid_p):
                offset += _dur(mid_p)

    with open(SRT_OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(entries))
    print(f"Built combined SRT: {SRT_OUT} ({len(entries)} cues)")
    return SRT_OUT


if __name__ == "__main__":
    assert 55 <= len(TITLE) <= 75, f"Title length {len(TITLE)}"
    assert sum(len(t) for t in TAGS) < 480, "Tags too long"

    srt_path = build_combined_srt()
    yt = yu.authenticate_youtube()

    # 1. Direct Public Upload (no scheduling)
    vid = yu.upload_video(yt, VIDEO_PATH, TITLE, DESCRIPTION, tags=TAGS, privacy="public")
    new_url = f"https://www.youtube.com/watch?v={vid}"

    # 2. Custom Character-Driven Thumbnail
    yu.upload_thumbnail(yt, vid, THUMB_PATH)

    # 3. English Captions for full search indexing
    try:
        yu.upload_caption(yt, vid, srt_path)
    except Exception as e:
        print("Caption upload note:", e)

    # 4. Add to Binge Playlist
    try:
        yt.playlistItems().insert(
            part="snippet",
            body={"snippet": {"playlistId": PLAYLIST_ID, "resourceId": {"kind": "youtube#video", "videoId": vid}}},
        ).execute()
        print("Added to playlist:", PLAYLIST_ID)
    except Exception as e:
        print("Playlist note:", e)

    # 5. Update paired Short ZDzRG5uuhVU description to point to new URL
    try:
        sresp = yt.videos().list(part="snippet", id=SHORT_ID).execute()
        ssn = sresp["items"][0]["snippet"]
        ssn["description"] = re.sub(r"https://www\.youtube\.com/watch\?v=[\w-]+", new_url, ssn["description"])
        yt.videos().update(part="snippet", body={"id": SHORT_ID, "snippet": ssn}).execute()
        print("Updated Short", SHORT_ID, "to link to", new_url)
    except Exception as e:
        print("Short link update note:", e)

    # 6. Immediate engagement comment
    try:
        yt.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": vid,
                    "topLevelComment": {
                        "snippet": {
                            "textOriginal": (
                                "Which exploit or boss fight in Chapters 1-19 was your favorite? "
                                f"Watch the 50-sec Short here: https://www.youtube.com/shorts/{SHORT_ID} — Subscribe for Part 2!"
                            )
                        }
                    },
                }
            },
        ).execute()
        print("Posted engagement comment on", vid)
    except Exception as e:
        print("Comment note:", e)

    print("DONE! Direct Public URL:", new_url)
