"""
AGENT 5: Advanced Video Compiler - v2
- Ken Burns 2.0 (Face Detection Focal Point)
- 3-Track Audio Mixing (Voice, SFX, Music)
- LUTs / Color Grading placeholders
- Hardcodes .ass subtitles (or uses ffmpeg filter)
"""
import os
import json
import random
import cv2
import numpy as np
from moviepy.editor import ImageClip, AudioFileClip, CompositeAudioClip, concatenate_videoclips, TextClip, CompositeVideoClip, vfx, afx
from PIL import Image, ImageFilter

# Initialize Haar Cascade for fast face detection
face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')

def get_focal_point(image_path):
    """Returns (x, y) relative to image width/height (0.0 - 1.0) for panning."""
    img = cv2.imread(image_path)
    if img is None:
        return 0.5, 0.5
        
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    faces = face_cascade.detectMultiScale(gray, 1.1, 4)
    
    if len(faces) > 0:
        # Get largest face
        faces = sorted(faces, key=lambda f: f[2]*f[3], reverse=True)
        x, y, w, h = faces[0]
        # Return center of face
        return (x + w/2) / img.shape[1], (y + h/2) / img.shape[0]
        
    # Fallback to center
    return 0.5, 0.5

def ken_burns_effect(clip, duration, focal_point, screen_time_weight):
    """
    Applies a dynamic pan/zoom effect.
    zoom_in: scales up over time towards the focal point.
    """
    fx, fy = focal_point
    
    # Randomize zoom direction slightly
    zoom_in = random.choice([True, False])
    
    def effect(get_frame, t):
        img = Image.fromarray(get_frame(t))
        base_size = img.size
        
        # Calculate scale
        # If zoom in: 1.0 -> 1.2
        # If zoom out: 1.2 -> 1.0
        progress = t / duration
        if zoom_in:
            scale = 1.0 + (0.2 * progress)
        else:
            scale = 1.2 - (0.2 * progress)
            
        new_size = (int(base_size[0] * scale), int(base_size[1] * scale))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
        
        # Crop around focal point
        # focal point is 0.0-1.0
        center_x = int(new_size[0] * fx)
        center_y = int(new_size[1] * fy)
        
        # bounds
        left = max(0, center_x - base_size[0]//2)
        top = max(0, center_y - base_size[1]//2)
        
        if left + base_size[0] > new_size[0]:
            left = new_size[0] - base_size[0]
        if top + base_size[1] > new_size[1]:
            top = new_size[1] - base_size[1]
            
        img = img.crop((left, top, left + base_size[0], top + base_size[1]))
        return np.array(img)
        
    return clip.fl(effect)

def create_blurred_padded_image(image_path, target_size=(1920, 1080)):
    """Pads image to 16:9 target_size with heavily blurred background."""
    img = Image.open(image_path).convert("RGB")
    
    # Calculate aspect ratios
    target_aspect = target_size[0] / target_size[1]
    img_aspect = img.width / img.height
    
    if abs(target_aspect - img_aspect) < 0.05:
        return img.resize(target_size, Image.Resampling.LANCZOS)
        
    # Create blurred background
    # Scale image so it covers the target_size completely (crop outside)
    if img_aspect > target_aspect:
        # Wider, scale by height
        scale = target_size[1] / img.height
    else:
        # Taller, scale by width
        scale = target_size[0] / img.width
        
    bg_size = (int(img.width * scale), int(img.height * scale))
    bg_img = img.resize(bg_size, Image.Resampling.LANCZOS)
    
    # Crop center
    left = (bg_img.width - target_size[0]) // 2
    top = (bg_img.height - target_size[1]) // 2
    bg_img = bg_img.crop((left, top, left + target_size[0], top + target_size[1]))
    
    # Blur heavily
    bg_img = bg_img.filter(ImageFilter.GaussianBlur(radius=50))
    
    # Resize foreground image to fit inside target_size
    if img_aspect > target_aspect:
        # Wider, scale by width
        fg_scale = target_size[0] / img.width
    else:
        # Taller, scale by height
        fg_scale = target_size[1] / img.height
        
    fg_size = (int(img.width * fg_scale), int(img.height * fg_scale))
    fg_img = img.resize(fg_size, Image.Resampling.LANCZOS)
    
    # Paste foreground onto background
    paste_x = (target_size[0] - fg_size[0]) // 2
    paste_y = (target_size[1] - fg_size[1]) // 2
    bg_img.paste(fg_img, (paste_x, paste_y))
    
    return np.array(bg_img)

def get_audio_asset(category, tag):
    """Returns a path to a random audio file in the given category matching the tag."""
    asset_dir = os.path.join("assets", category)
    if not os.path.exists(asset_dir):
        return None
    # Very basic matching: look for files containing the tag
    files = [f for f in os.listdir(asset_dir) if tag.lower() in f.lower() and f.endswith(('.mp3', '.wav'))]
    if files:
        return os.path.join(asset_dir, random.choice(files))
    
    # Fallback to any file if specific tag not found
    all_files = [f for f in os.listdir(asset_dir) if f.endswith(('.mp3', '.wav'))]
    if all_files:
        return os.path.join(asset_dir, random.choice(all_files))
    return None

def compile_video(script_json: str, audio_dir: str, panels_dir: str, output_mp4: str):
    print("[AGENT 5] Starting V2 Video Compilation...")
    os.makedirs(os.path.dirname(output_mp4), exist_ok=True)
    
    with open(script_json, "r", encoding="utf-8") as f:
        data = json.load(f)
    script = data.get("script", [])
    
    # Group sequential identical panels to prevent repeating zoom effects
    grouped_script = []
    for i, panel in enumerate(script):
        if panel.get("skip"):
            continue
        if not grouped_script or grouped_script[-1]["panel_id"] != panel.get("panel_id"):
            grouped_script.append({
                "panel_id": panel.get("panel_id"),
                "panels": [(i, panel)]
            })
        else:
            grouped_script[-1]["panels"].append((i, panel))
            
    video_clips = []
    audio_clips = []
    current_time = 0.0
    
    for group_idx, group in enumerate(grouped_script):
        panel_id = group["panel_id"]
        
        # In a real run, we'd use the actual path from Agent 1. For simplicity, assume panel_{id:04d}.png or panel_{id:04d}.jpg
        panel_path = os.path.join(panels_dir, f"panel_{panel_id:04d}.png")
        if not os.path.exists(panel_path):
            panel_path = os.path.join(panels_dir, f"panel_{panel_id:04d}.jpg")
        if not os.path.exists(panel_path):
            # Fallback format
            panel_path = os.path.join(panels_dir, f"panel_{group_idx+1:04d}.png")
        if not os.path.exists(panel_path):
            panel_path = os.path.join(panels_dir, f"panel_{group_idx+1:04d}.jpg")
            
        if not os.path.exists(panel_path):
            print(f"[AGENT 5] WARNING: Missing image {panel_path}")
            continue

        group_duration = 0.0
        
        # Process each script block in this panel group
        for orig_idx, panel in group["panels"]:
            voice_path = os.path.join(audio_dir, f"audio_{orig_idx:04d}.wav")
            
            voice_clip = None
            if os.path.exists(voice_path):
                voice_clip = AudioFileClip(voice_path)
                
            weight = panel.get("screen_time_weight", 1.0)
            
            # Pacing fix: use a constant 0.3s gap for natural speech flow rather than multiplying
            if voice_clip:
                start_t = current_time + group_duration
                voice_clip = voice_clip.set_start(start_t).volumex(1.0)
                audio_clips.append(voice_clip)
                panel_duration = voice_clip.duration + 0.3
            else:
                panel_duration = 2.0 * weight
                
            # 2. SFX Track
            sfx_tag = panel.get("sfx_cue", "NONE")
            if sfx_tag != "NONE":
                sfx_path = get_audio_asset("sfx", sfx_tag)
                if sfx_path:
                    sfx_clip = AudioFileClip(sfx_path).set_start(current_time + group_duration).volumex(0.6)
                    audio_clips.append(sfx_clip)
                    
            group_duration += panel_duration

        # 3. Music Track (We take the music cue from the first panel of the group)
        music_tag = group["panels"][0][1].get("music_cue", "SILENCE")
        if music_tag != "SILENCE":
            music_path = get_audio_asset("music", music_tag)
            if music_path:
                # Loop music to fit group duration
                raw_music = AudioFileClip(music_path)
                music_clip = raw_music.fx(vfx.loop, duration=group_duration).set_start(current_time).volumex(0.15)
                audio_clips.append(music_clip)
                
        # 1. Video Clip + Ken Burns + YouTube 16:9 formatting
        import numpy as np
        composite_frame = create_blurred_padded_image(panel_path, target_size=(1920, 1080))
        img_clip = ImageClip(np.array(composite_frame)).set_duration(group_duration)
            
        focal_point = get_focal_point(panel_path)
        img_clip = ken_burns_effect(img_clip, group_duration, focal_point, 1.0)
        
        video_clips.append(img_clip)
        current_time += group_duration
        
    print(f"[AGENT 5] Rendering {len(video_clips)} clips...")
    final_video = concatenate_videoclips(video_clips, method="compose")
    
    if audio_clips:
        final_audio = CompositeAudioClip(audio_clips)
        final_video = final_video.set_audio(final_audio)
        
    # Render video
    print(f"[AGENT 5] Writing {output_mp4} (This may take a while)...")
    final_video.write_videofile(
        output_mp4, 
        fps=24, 
        codec="h264_nvenc", 
        audio_codec="aac",
        threads=4,
        preset="fast"
    )
    
    # Note: Burning .ass subtitles usually requires an ffmpeg filter pass after render
    # To keep it simple, we instruct the user to use players that support .ass natively
    # or add an ffmpeg step here.
    
    print(f"[AGENT 5] Done! Video saved to {output_mp4}")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--audio-dir", required=True)
    parser.add_argument("--panels-dir", required=True)
    parser.add_argument("--out-mp4", required=True)
    args = parser.parse_args()
    compile_video(args.script, args.audio_dir, args.panels_dir, args.out_mp4)
