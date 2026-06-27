# YouTube Upload Setup Guide

## Prerequisites

1. **Google Cloud Project**
   - Go to [Google Cloud Console](https://console.cloud.google.com/)
   - Create a new project or select existing one
   - Enable **YouTube Data API v3**

2. **OAuth 2.0 Credentials**
   - Go to "Credentials" → "Create Credentials" → "OAuth client ID"
   - Application type: **Desktop app**
   - Download the JSON file as `youtube_client_secret.json`
   - Place it in: `workspace/youtube_client_secret.json`

3. **Install Dependencies**
   ```bash
   pip install -r requirements.txt
   ```

## First-Time Authentication

When you run the uploader for the first time:

1. The script will open a browser window
2. Sign in with your Google account
3. Grant YouTube upload permissions
4. Browser will redirect to `http://localhost:8080`
5. Credentials are cached in `workspace/.credentials/`

## Upload Privacy Settings

The pipeline uploads as **PUBLIC** by default. To change:

- **Public**: Anyone can see the video
- **Unlisted**: Only people with the link can see
- **Private**: Only you can see

Edit `agents/orchestrator.py` line ~280:
```python
privacy = "public"  # Change to "private" or "unlisted"
```

## Quota Limits

YouTube API has daily quota limits:
- **Upload**: 1600 units per video
- **Daily limit**: 10,000 units (~6 uploads/day)
- Request quota increase at [Google Cloud Console](https://console.cloud.google.com/quotas)

## Troubleshooting

### "Authentication failed"
- Delete `workspace/.credentials/` and re-authenticate
- Ensure `youtube_client_secret.json` is in correct location

### "Quota exceeded"
- Wait 24 hours for quota reset
- Request quota increase from Google Cloud Console

### "Insufficient permissions"
- Ensure YouTube Data API v3 is enabled
- Re-authenticate with correct Google account

### "File too large"
- YouTube limit: 256 GB or 12 hours (whichever is less)
- Check video file size before upload

## Verify Upload

After successful upload:
- Upload record saved to: `workspace/uploads/upload_<VIDEO_ID>.json`
- Contains: video URL, title, upload timestamp, privacy status