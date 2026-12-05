"""Upload and schedule Scoundrel First Prince Part 3 (Ch 46-62) for Dec 4, 9:00 PM IST."""
import youtube_uploader as yu

TITLE = "They Thought the Disgraced Prince Was Dead—He Came Back to Destroy Them [46-62] | Manhwa Recap"
DESCRIPTION = """I Became the Scoundrel First Prince Part 3 manhwa recap covering Chapters 46 to 62 in full! After burning his own life force in the brutal northern war, everyone believed First Prince Idrian Leonberger was finished for good. Instead, the ancient Dragon Slayer sword Gruhorn pulls him straight into a deadly royal conspiracy—and the nobles who betrayed him are about to pay the price.

In Part 3 (Chapters 46–62), you'll follow:
▶ The aftermath of the northern battle and Idrian's survival
▶ Uncovering the treacherous nobles conspiring against the royal bloodline
▶ Pushing Gruhorn's Dragon Slayer power and mana heart to new heights
▶ Brutal confrontations as the once-mocked lazy prince strikes back

Also known as "I Became the Rogue First Prince", "Became the Lout First Prince", and "I Became the First Prince: Legend of Sword's Song".

==========================
📺 Missed Part 1 (Chapters 1–20)? Watch it here: https://www.youtube.com/watch?v=g7C5jJ9hDew
📺 Missed Part 2 (Chapters 21–45)? Watch it here: https://www.youtube.com/watch?v=CzoD-iKevV0
🔔 Subscribe to Manhwa Star for Part 4 coming next!

#ManhwaRecap #ScoundrelFirstPrince #WebtoonRecap #OverpoweredMC #FantasyManhwa #ActionManhwa #Manhwa2026"""

TAGS = [
    "I Became the Scoundrel First Prince",
    "I Became the Scoundrel First Prince part 3",
    "I Became the Scoundrel First Prince manhwa recap",
    "I Became the Rogue First Prince",
    "Legend of Swords Song manhwa",
    "manhwa recap",
    "webtoon recap",
    "manga recap",
    "overpowered mc",
    "fantasy manhwa recap",
    "sword master manhwa",
    "action manhwa 2026",
    "full manhwa recap",
    "manhwa explained",
    "best manhwa recap",
    "anime recap",
]

VIDEO_PATH = r"D:\manhwa_recap_work\scoundrel_first_prince_part3_46_62_v2_16x9\scoundrel_first_prince_ch46_to_62_part3_16x9.mp4"
THUMB_PATH = r"D:\manhwa_recap_work\scoundrel_first_prince_part3_46_62_v2_16x9\thumbnails\thumb_part3.jpg"
PLAYLIST_ID_SERIES = "PLYq4618p0SEU"
PLAYLIST_ID_BINGE = "PLXwCSZmV2tKc"
PUBLISH_AT = "2026-12-04T15:30:00Z"  # Dec 4, 2026 9:00 PM IST / 10:30 AM EST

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
    for pl in (PLAYLIST_ID_SERIES, PLAYLIST_ID_BINGE):
        try:
            yt.playlistItems().insert(
                part="snippet",
                body={"snippet": {"playlistId": pl, "resourceId": {"kind": "youtube#video", "videoId": vid}}},
            ).execute()
            print("Added to playlist:", pl)
        except Exception as e:
            print("Playlist note:", pl, e)
    print(f"Scheduled Part 3 URL: https://www.youtube.com/watch?v={vid} | publishAt={PUBLISH_AT}")
