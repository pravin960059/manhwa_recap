import os
import re
import json
import argparse
from typing import List, Optional, Tuple
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

PLAYLIST_ID_RE = re.compile(r"^PL[A-Za-z0-9_-]{11,32}$")


def load_channel_config(config_path: str = "config/channel_config.json") -> dict:
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "channel_name": "Manhwa Star",
        "binge_playlist_id": "PLXwCSZmV2tKc",
        "default_privacy": "unlisted",
        "caption_mode": "soft_srt",
        "max_title_chars_mobile_safe": 72,
        "max_title_chars_hard": 95,
        "max_hashtags": 4,
        "max_tag_chars": 480,
    }


def validate_upload_metadata(
    title: str,
    description: str,
    tags: List[str],
    playlist_id: Optional[str],
    chapters: List[Tuple[str, str]],
) -> List[str]:
    """Validate YouTube upload metadata against Manhwa Star SEO & safety rules."""
    errors = []
    if len(title) > 95:
        errors.append(f"Title too long ({len(title)} chars > 95).")
    if not re.search(r"\[\d+-\d+\]", title):
        errors.append("Title missing chapter range badge (e.g. [1-20]).")
    if len(title) > 72 and title.find("[") > 68:
        errors.append("Chapter range [X-Y] will be truncated on mobile (>68 chars).")

    tag_str = ",".join(tags)
    if len(tag_str) > 480:
        errors.append(f"Tags exceed safe limit ({len(tag_str)}/480 chars).")

    hashtags = re.findall(r"#[A-Za-z0-9_]+", description)
    if len(hashtags) > 4:
        errors.append(f"Too many hashtags ({len(hashtags)} > 4).")

    if playlist_id and not PLAYLIST_ID_RE.match(playlist_id):
        errors.append(f"Invalid playlist ID '{playlist_id}' (expected PL... 13-34 chars).")

    if not chapters or chapters[0][0] != "0:00":
        errors.append("Chapters must start at '0:00'.")
    if len(chapters) < 6:
        errors.append(f"Too few chapters ({len(chapters)} < 6).")

    return errors


def verify_oauth_before_render(token_path: str = "token.json", scopes: Optional[List[str]] = None) -> None:
    """Fail fast before rendering if OAuth refresh token is expired or revoked."""
    if not os.path.exists(token_path):
        raise RuntimeError(f"YouTube OAuth token '{token_path}' not found. Run authenticate_youtube() first.")
    creds = Credentials.from_authorized_user_file(token_path, scopes or SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        with open(token_path, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
    elif not creds.valid:
        raise RuntimeError("YouTube OAuth token invalid. Re-run authenticate_youtube() first.")

# If modifying these scopes, delete the file token.json.
SCOPES = [
    'https://www.googleapis.com/auth/youtube.upload',
    'https://www.googleapis.com/auth/youtube.force-ssl',
]

def authenticate_youtube():
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                'client_secret.json', SCOPES)
            creds = flow.run_local_server(port=8765, open_browser=True)
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
    return build('youtube', 'v3', credentials=creds)

def upload_video(youtube, file_path, title, description, tags=None, privacy='unlisted', publish_at=None):
    if tags is None:
        tags = ["manhwa", "manga", "anime", "comic recap"]

    status_body = {
        'privacyStatus': 'private' if publish_at else privacy
    }
    if publish_at:
        status_body['publishAt'] = publish_at
        print(f"Uploading {file_path} to YouTube (scheduled publishAt={publish_at})...")
    else:
        print(f"Uploading {file_path} to YouTube (privacy={privacy})...")
    print(f"Title: {title}")
    
    body = {
        'snippet': {
            'title': title,
            'description': description,
            'tags': tags,
            'categoryId': '1'  # Film & Animation
        },
        'status': status_body
    }

    media = MediaFileUpload(file_path, chunksize=-1, resumable=True)
    request = youtube.videos().insert(
        part=','.join(body.keys()),
        body=body,
        media_body=media
    )

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"Uploaded {int(status.progress() * 100)}%")

    print(f"Video uploaded successfully! Video ID: {response['id']}")
    return response['id']

def upload_caption(youtube, video_id, subtitle_file):
    print(f"Uploading subtitles {subtitle_file} for video {video_id}...")
    body = {
        'snippet': {
            'videoId': video_id,
            'language': 'en',
            'name': 'English Captions',
            'isDraft': False
        }
    }
    media = MediaFileUpload(subtitle_file, chunksize=-1, resumable=True)
    request = youtube.captions().insert(
        part=','.join(body.keys()),
        body=body,
        media_body=media
    )
    response = request.execute()
    print(f"Subtitles uploaded! Caption ID: {response['id']}")
    return response['id']

def upload_thumbnail(youtube, video_id, thumbnail_file):
    print(f"Uploading thumbnail {thumbnail_file} for video {video_id}...")
    media = MediaFileUpload(thumbnail_file)
    request = youtube.thumbnails().set(
        videoId=video_id,
        media_body=media
    )
    response = request.execute()
    print("Thumbnail uploaded successfully!")
    return response

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Upload a video to YouTube.')
    parser.add_argument('--file', required=True, help='Path to the video file to upload.')
    parser.add_argument('--title', required=True, help='Video title.')
    parser.add_argument('--description', required=True, help='Video description.')
    parser.add_argument('--subtitle', required=False, help='Path to the subtitle file (.vtt or .srt)')
    parser.add_argument('--thumbnail', required=False, help='Path to the thumbnail image (.jpg or .png, <2MB)')
    parser.add_argument('--tags', required=False, help='Comma-separated list of tags')
    parser.add_argument('--privacy', default='unlisted', choices=['private', 'unlisted', 'public'], help='Video privacy status')
    parser.add_argument('--public', action='store_true', help='Publish immediately as public (overrides default unlisted)')
    parser.add_argument('--skip-srt-upload', action='store_true', help='Skip soft SRT upload (use when captions are burned in)')
    parser.add_argument('--publish-at', required=False, help='ISO-8601 UTC timestamp to schedule publish (e.g. 2026-11-28T15:00:00Z)')
    
    args = parser.parse_args()
    tag_list = [t.strip() for t in args.tags.split(',')] if args.tags else None
    effective_privacy = 'public' if args.public else args.privacy
    
    youtube = authenticate_youtube()
    video_id = upload_video(youtube, args.file, args.title, args.description, tags=tag_list, privacy=effective_privacy, publish_at=args.publish_at)
    if not args.skip_srt_upload and args.subtitle and os.path.exists(args.subtitle):
        upload_caption(youtube, video_id, args.subtitle)
    if args.thumbnail and os.path.exists(args.thumbnail):
        upload_thumbnail(youtube, video_id, args.thumbnail)
