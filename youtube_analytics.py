"""YouTube Analytics API v2 + Data API v3 live video stats checker."""
import argparse
import datetime
import os
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

ANALYTICS_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


def get_credentials(token_path="token_analytics.json", client_secret="client_secret.json"):
    creds = None
    if os.path.exists(token_path):
        creds = Credentials.from_authorized_user_file(token_path, ANALYTICS_SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(client_secret, ANALYTICS_SCOPES)
            creds = flow.run_local_server(port=8766, open_browser=True)
        with open(token_path, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
    return creds


def print_report(video_id: str, days: int = 28):
    creds = get_credentials()
    yt_data = build("youtube", "v3", credentials=creds)
    yt_analytics = build("youtubeAnalytics", "v2", credentials=creds)

    v_resp = yt_data.videos().list(part="snippet,status,statistics,processingDetails", id=video_id).execute()
    items = v_resp.get("items", [])
    if items:
        item = items[0]
        print("=== Live Video Status (Data API v3) ===")
        print("Title:", item["snippet"]["title"])
        print("Privacy:", item["status"]["privacyStatus"])
        print("Processing:", item["processingDetails"]["processingStatus"])
        print("Stats:", item.get("statistics", {}))

    end_date = datetime.date.today().isoformat()
    start_date = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()

    print(f"\n=== Video Analytics ({start_date} to {end_date}) ===")
    a_resp = yt_analytics.reports().query(
        ids="channel==MINE",
        startDate=start_date,
        endDate=end_date,
        metrics="views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,likes,comments,subscribersGained",
        filters=f"video=={video_id}",
    ).execute()
    print("Headers:", [h["name"] for h in a_resp.get("columnHeaders", [])])
    print("Rows:", a_resp.get("rows", []))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check YouTube Analytics for a video.")
    parser.add_argument("--video-id", default="g7C5jJ9hDew", help="YouTube video ID")
    parser.add_argument("--days", type=int, default=28, help="Lookback window in days")
    args = parser.parse_args()
    print_report(args.video_id, args.days)
