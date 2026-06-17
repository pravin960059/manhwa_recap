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

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Upload a video to YouTube.')
    parser.add_argument('--file', required=True, help='Path to the video file to upload.')
    parser.add_argument('--title', required=True, help='Video title.')
    parser.add_argument('--description', required=True, help='Video description.')
    parser.add_argument('--subtitle', required=False, help='Path to the subtitle file (.vtt or .srt)')
    
    args = parser.parse_args()
    
    youtube = authenticate_youtube()
    video_id = upload_video(youtube, args.file, args.title, args.description)
    if args.subtitle and os.path.exists(args.subtitle):
        upload_caption(youtube, video_id, args.subtitle)
