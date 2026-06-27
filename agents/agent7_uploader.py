"""
AGENT 7: YouTube Uploader - v1
- Uploads final video with SEO metadata
- Sets visibility to PUBLIC by default
- Uses YouTube Data API v3
"""
import os
import json
import hashlib

def get_video_hash(video_path: str) -> str:
    """Generate SHA256 hash of video for deduplication."""
    sha256 = hashlib.sha256()
    with open(video_path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            sha256.update(chunk)
    return sha256.hexdigest()

def upload_to_youtube(
    video_path: str,
    seo_metadata: dict,
    thumbnail_path: str,
    privacy_status: str = "public"
):
    """
    Upload video to YouTube with metadata.
    
    Args:
        video_path: Path to final video MP4
        seo_metadata: Dict with title, description, tags
        thumbnail_path: Path to thumbnail image
        privacy_status: "public", "private", or "unlisted" (default: public)
    """
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
        from googleapiclient.errors import HttpError
    except ImportError:
        print("[AGENT 7] ERROR: YouTube API libraries not installed.")
        print("Install with: pip install google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client")
        return False
    
    SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube"]
    
    title = seo_metadata.get("title", "Manhwa Recap")
    description = seo_metadata.get("description", "")
    tags = seo_metadata.get("tags", [])
    category_id = "24"  # Entertainment
    
    print(f"[AGENT 7] Uploading to YouTube: {title}")
    print(f"[AGENT 7] Privacy: {privacy_status.upper()}")
    
    try:
        # OAuth flow
        flow = InstalledAppFlow.from_client_secrets_file(
            "workspace/youtube_client_secret.json",
            SCOPES
        )
        credentials = flow.run_local_server(port=8080)
        
        # Build YouTube API client
        youtube = build("youtube", "v3", credentials=credentials)
        
        # Upload video
        request_body = {
            "snippet": {
                "title": title[:100],  # YouTube title limit
                "description": description[:5000],  # YouTube description limit
                "tags": tags[:50],  # YouTube tag limit
                "categoryId": category_id
            },
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": False
            }
        }
        
        media = MediaFileUpload(video_path, chunksize=1024*1024*100, resumable=True)
        
        response = youtube.videos().insert(
            part="snippet,status",
            body=request_body,
            media_body=media
        ).execute()
        
        video_id = response["id"]
        video_url = f"https://www.youtube.com/watch?v={video_id}"
        
        print(f"[AGENT 7] Upload successful! Video ID: {video_id}")
        print(f"[AGENT 7] URL: {video_url}")
        
        # Upload thumbnail
        if os.path.exists(thumbnail_path):
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(thumbnail_path)
            ).execute()
            print(f"[AGENT 7] Thumbnail uploaded successfully")
        
        # Save upload record
        upload_record = {
            "video_id": video_id,
            "video_url": video_url,
            "title": title,
            "uploaded_at": response["snippet"]["publishedAt"],
            "privacy_status": privacy_status,
            "video_hash": get_video_hash(video_path)
        }
        
        upload_dir = os.path.join("workspace", "uploads")
        os.makedirs(upload_dir, exist_ok=True)
        with open(os.path.join(upload_dir, f"upload_{video_id}.json"), "w", encoding="utf-8") as f:
            json.dump(upload_record, f, indent=2)
        
        return True
        
    except HttpError as e:
        if e.resp.status == 401:
            print("[AGENT 7] ERROR: Authentication failed. Please re-authenticate.")
        elif e.resp.status == 403:
            print("[AGENT 7] ERROR: Quota exceeded or insufficient permissions.")
        else:
            print(f"[AGENT 7] ERROR: YouTube API error: {e}")
        return False
    except FileNotFoundError as e:
        print(f"[AGENT 7] ERROR: File not found: {e}")
        return False
    except Exception as e:
        print(f"[AGENT 7] ERROR: Unexpected error: {e}")
        return False


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--video", required=True, help="Path to final video MP4")
    parser.add_argument("--seo-json", required=True, help="Path to SEO metadata JSON")
    parser.add_argument("--thumbnail", required=True, help="Path to thumbnail image")
    parser.add_argument("--privacy", default="public", choices=["public", "private", "unlisted"], help="Upload privacy setting")
    args = parser.parse_args()
    
    with open(args.seo_json, "r", encoding="utf-8") as f:
        seo_metadata = json.load(f)
    
    success = upload_to_youtube(
        args.video,
        seo_metadata,
        args.thumbnail,
        args.privacy
    )
    
    if success:
        print("[AGENT 7] Upload complete!")
    else:
        print("[AGENT 7] Upload failed.")