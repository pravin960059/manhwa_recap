"""Upload the RE:START vertical Short, cross-linking to the full-length recap."""
import youtube_uploader as yu

LONG_VIDEO_URL = "https://www.youtube.com/watch?v=aZ6nBiHTUrQ"  # filled in after upload_restart_regressed_player.py completes

SHORT_FILE = r"workspace/shorts/short_restart_murdered.mp4"
TITLE = "They Murdered the #1 Player in Real Life… Then He Woke Up 5 Years Earlier #Shorts"
DESCRIPTION = (
    "The world's #1 gamer was assassinated in real life by the rival guild leaders—instead of dying, "
    "Shin Hagiri wakes up five years in the past on launch day with every exploit and future event memorized. "
    f"Watch the full 51-minute recap (Chapters 1-19) here: {LONG_VIDEO_URL}\n\n"
    "#Shorts #ManhwaRecap #RegressedPlayer #RegressionManhwa #RevengeManhwa #OPMC #ReStart"
)
TAGS = [
    "RE:START The Strongest Legend of the Regressed Player",
    "manhwa recap",
    "webtoon recap",
    "regression manhwa",
    "revenge manhwa",
    "vrmmo manhwa",
    "game manhwa",
    "overpowered mc",
    "shorts",
]

if __name__ == "__main__":
    assert "FILL_AFTER_LONG_UPLOAD" not in DESCRIPTION, "Fill LONG_VIDEO_URL first"
    assert len(TITLE) <= 100, f"Title too long: {len(TITLE)} chars"
    yt = yu.authenticate_youtube()
    vid = yu.upload_video(yt, SHORT_FILE, TITLE, DESCRIPTION, tags=TAGS, privacy="public")
    print("UPLOADED_SHORT_URL:", f"https://www.youtube.com/shorts/{vid}")
