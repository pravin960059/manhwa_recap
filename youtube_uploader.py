import os
import argparse
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# If modifying these scopes, delete the file token.json.
SCOPES = ['https://www.googleapis.com/auth/youtube.upload', 'https://www.googleapis.com/auth/youtube.force-ssl']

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
            creds = flow.run_local_server(port=0)
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
    return build('youtube', 'v3', credentials=creds)

def upload_video(youtube, file_path, title, description, tags=None):
    if tags is None:
        tags = ["manhwa", "manga", "anime", "comic recap"]
        
    print(f"Uploading {file_path} to YouTube...")
    print(f"Title: {title}")
    
    body = {
        'snippet': {
            'title': title,
            'description': description,
            'tags': tags,
            'categoryId': '1'  # Film & Animation
        },
        'status': {
            'privacyStatus': 'private'
        }
    }

    # Use 256MB chunks so we can actually resume if a single chunk fails
    chunk_size = 256 * 1024 * 1024
    media = MediaFileUpload(file_path, chunksize=chunk_size, resumable=True)
    request = youtube.videos().insert(
        part=','.join(body.keys()),
        body=body,
        media_body=media
    )

    response = None
    error_count = 0
    import time
    import httplib2
    import socket
    
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                print(f"Uploaded {int(status.progress() * 100)}%")
                error_count = 0  # reset on success
        except (httplib2.HttpLib2Error, IOError, socket.error, Exception) as e:
            error_count += 1
            if error_count > 10:
                print(f"Failed after 10 retries: {e}")
                raise
            
            sleep_time = (2 ** error_count)
            print(f"Network error: {e}. Retrying in {sleep_time} seconds...")
            time.sleep(sleep_time)

    print(f"Video uploaded successfully! Video ID: {response['id']}")
    return response['id']

def upload_thumbnail(youtube, video_id, thumbnail_file):
    print(f"Uploading thumbnail {thumbnail_file} for video {video_id}...")
    request = youtube.thumbnails().set(
        videoId=video_id,
        media_body=MediaFileUpload(thumbnail_file)
    )
    response = request.execute()
    print(f"Thumbnail uploaded successfully!")
    return response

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

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Upload a video to YouTube.')
    parser.add_argument('--file', required=True, help='Path to the video file to upload.')
    parser.add_argument('--title', required=True, help='Video title.')
    parser.add_argument('--description', required=True, help='Video description.')
    parser.add_argument('--subtitle', required=False, help='Path to the subtitle file (.vtt or .srt)')
    parser.add_argument('--thumbnail', required=False, help='Path to the thumbnail image (.jpg or .png)')
    
    args = parser.parse_args()
    
    youtube = authenticate_youtube()
    video_id = upload_video(youtube, args.file, args.title, args.description)
    if args.subtitle and os.path.exists(args.subtitle):
        upload_caption(youtube, video_id, args.subtitle)
    if args.thumbnail and os.path.exists(args.thumbnail):
        upload_thumbnail(youtube, video_id, args.thumbnail)
