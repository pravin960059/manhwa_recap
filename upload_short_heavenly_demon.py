"""Upload the Heavenly Demon Tower vertical Short and post an engagement comment on the full video."""
import youtube_uploader as yu

LONG_VIDEO_ID = "DLhIY3xWgXI"
LONG_VIDEO_URL = f"https://www.youtube.com/watch?v={LONG_VIDEO_ID}"

SHORT_FILE = r"D:\manhwa_recap_work\heavenly_demon_tower_20ch_16x9\shorts\short_hdt_trash_rank.mp4"
TITLE = "Everyone Mocked His 'Heavenly Demon' Rank… Until He Entered the Tower #Shorts #ManhwaRecap"
DESCRIPTION = (
    "Kang Han's body grew stronger even while he slept—then he awakened a bizarre rank called the Heavenly Demon. "
    f"Watch the full 59-minute recap (Chapters 1-20) here: {LONG_VIDEO_URL}\n\n"
    "#Shorts #ManhwaRecap #HeavenlyDemon #TowerManhwa #OverpoweredMC #ActionManhwa #WebtoonRecap"
)
TAGS = [
    "The Heavenly Demon Destroys the Tower",
    "manhwa recap",
    "manhwa shorts",
    "webtoon recap",
    "heavenly demon manhwa",
    "tower manhwa",
    "overpowered mc",
    "action manhwa",
    "shorts",
    "anime recap",
]

if __name__ == "__main__":
    assert len(TITLE) <= 100, f"Title too long: {len(TITLE)} chars"
    yt = yu.authenticate_youtube()
    vid = yu.upload_video(yt, SHORT_FILE, TITLE, DESCRIPTION, tags=TAGS, privacy="public")
    short_url = f"https://www.youtube.com/shorts/{vid}"
    print("UPLOADED_SHORT_URL:", short_url)
    try:
        yt.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": LONG_VIDEO_ID,
                    "topLevelComment": {
                        "snippet": {
                            "textOriginal": (
                                f"Welcome to Manhwa Star! Which floor or fight from Chapters 1-20 was your favorite? "
                                f"Also check out the 48-sec Short: {short_url} — Subscribe for Part 2!"
                            )
                        }
                    },
                }
            },
        ).execute()
        print("Posted engagement comment on", LONG_VIDEO_ID)
    except Exception as e:
        print("Comment note:", e)
