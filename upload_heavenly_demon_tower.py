import youtube_uploader as yu

TITLE = "Everyone Mocked His 'Heavenly Demon' Rank—Until He Shattered the Tower [1-20] | Manhwa Recap"
DESCRIPTION = """The Heavenly Demon Destroys the Tower manhwa recap covering Chapters 1 to 20 in full! Ten years after the mysterious Towers of Infinity appeared across the world, Kang Han lived with a strange physique that grew stronger and more muscular even while he slept. Everything changed the day he awakened a bizarre, unheard-of ability—the Heavenly Demon—and stepped into the tower to prove every doubter wrong.

In Part 1 (Chapters 1–20), you'll follow:
▶ Kang Han's unusual sleeping-growth physique and his awakening as the Heavenly Demon
▶ Why everyone underestimated his strange class and rank inside the Tower of Infinity
▶ His first brutal tower trials, martial arts breakthroughs, and hidden power reveals
▶ Dominating rivals and climbing floors at a terrifying pace

Watch the full story from the beginning with dynamic pacing, story-first narration, and zero filler!

🔔 Subscribe to Manhwa Star and turn on notifications for Part 2!

#ManhwaRecap #TheHeavenlyDemonDestroysTheTower #HeavenlyDemon #TowerManhwa #WebtoonRecap #OverpoweredMC #ActionManhwa #FantasyManhwa #Manhwa2026"""

TAGS = [
    "The Heavenly Demon Destroys the Tower",
    "The Heavenly Demon Destroys the Tower manhwa recap",
    "Heavenly Demon manhwa recap",
    "Tower manhwa recap",
    "manhwa recap",
    "webtoon recap",
    "manga recap",
    "overpowered mc manhwa",
    "murim tower manhwa",
    "action manhwa recap",
    "fantasy manhwa recap",
    "best manhwa recap",
    "full manhwa recap",
    "manhwa explained",
    "manhwa 2026",
    "anime recap",
]

VIDEO_PATH = r"D:\manhwa_recap_work\heavenly_demon_tower_20ch_16x9\heavenly_demon_tower_ch1_to_20_16x9.mp4"
THUMB_PATH = r"D:\manhwa_recap_work\heavenly_demon_tower_20ch_16x9\thumbnails\thumb_heavenly_demon_tower.jpg"
PUBLISH_AT = "2026-12-03T15:30:00Z"  # Dec 3, 2026 9:00 PM IST / 10:30 AM EST

if __name__ == "__main__":
    yt = yu.authenticate_youtube()
    vid = yu.upload_video(
        yt,
        VIDEO_PATH,
        TITLE,
        DESCRIPTION,
        tags=TAGS,
        privacy="private",
        publish_at=PUBLISH_AT,
    )
    yu.upload_thumbnail(yt, vid, THUMB_PATH)
    try:
        yt.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": vid,
                    "topLevelComment": {
                        "snippet": {
                            "textOriginal": (
                                "Welcome to Manhwa Star! Which floor or fight from Chapters 1-20 was your favorite? "
                                "Drop a comment and subscribe for Part 2!"
                            )
                        }
                    },
                }
            },
        ).execute()
    except Exception as e:
        print("Pinned comment note (normal if video is scheduled private):", e)
    print(f"Scheduled Video URL: https://www.youtube.com/watch?v={vid} | publishAt={PUBLISH_AT}")
