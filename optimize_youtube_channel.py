"""Apply immediate YouTube API optimizations: Part 2 title, Series Playlist, and engagement comments."""
import youtube_uploader as yu

yt = yu.authenticate_youtube()

# 1. Update Part 2 title to include 'Manhwa Recap' + curiosity hook
v2 = yt.videos().list(part="snippet", id="wOAW9kYlP-Q").execute()["items"][0]
snippet2 = v2["snippet"]
snippet2["title"] = "The Trash Prince Marches to War [21-45] | Scoundrel First Prince Manhwa Recap"
yt.videos().update(part="snippet", body={"id": "wOAW9kYlP-Q", "snippet": snippet2}).execute()
print("Updated Part 2 title:", snippet2["title"])

# 2. Create Series Playlist for Scoundrel First Prince and add Part 1 & Part 2
pl = yt.playlists().insert(
    part="snippet,status",
    body={
        "snippet": {
            "title": "I Became the Scoundrel First Prince | Full Manhwa Recap",
            "description": "Complete story-first manhwa recap series for I Became the Scoundrel First Prince (Chapters 1-45+).",
        },
        "status": {"privacyStatus": "public"},
    },
).execute()
pl_id = pl["id"]
print("Created Playlist:", pl_id)

for vid in ("g7C5jJ9hDew", "wOAW9kYlP-Q"):
    yt.playlistItems().insert(
        part="snippet",
        body={
            "snippet": {
                "playlistId": pl_id,
                "resourceId": {"kind": "youtube#video", "videoId": vid},
            }
        },
    ).execute()
    print("Added to playlist:", vid)

# 3. Post engagement/navigation comments on all 3 videos
comments = {
    "g7C5jJ9hDew": (
        "Part 2 (Chapters 21-45) is LIVE now! Watch what happens when Idrian marches north to Valerhard: "
        "https://www.youtube.com/watch?v=wOAW9kYlP-Q — Pinning this so you can jump straight in!"
    ),
    "wOAW9kYlP-Q": (
        "Missed Part 1 (Chapters 1-20)? Catch up from the beginning here: "
        "https://www.youtube.com/watch?v=g7C5jJ9hDew — Part 3 (Chapters 46-62) is on the way!"
    ),
    "Tkiov3BYNyc": (
        "Which moment hit hardest in Chapters 1-25—Valdrova surrendering her heart, or Ferda rewriting their fate? "
        "Drop your thoughts below!"
    ),
}
for vid, text in comments.items():
    yt.commentThreads().insert(
        part="snippet",
        body={
            "snippet": {
                "videoId": vid,
                "topLevelComment": {"snippet": {"textOriginal": text}},
            }
        },
    ).execute()
    print("Posted comment on:", vid)
