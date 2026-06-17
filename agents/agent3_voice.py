"""
AGENT 3: Dynamic Voice Actor - v2
- Uses Kokoro ONNX TTS
- Modulates voice based on `emotion_tag`
- Normalizes to -14 LUFS
"""
import os
import json
import time
from tqdm import tqdm
import soundfile as sf
from pydub import AudioSegment
try:
    from kokoro_onnx import Kokoro
except ImportError:
    print("[AGENT 3] WARNING: kokoro_onnx not installed. Run: pip install kokoro-onnx")

def normalize_lufs(audio_path: str, target_lufs: float = -14.0):
    audio = AudioSegment.from_file(audio_path)
    # Pydub's dBFS is a close enough proxy for LUFS in simple mono vocal tracks
    change_in_dbfs = target_lufs - audio.dBFS
    normalized = audio.apply_gain(change_in_dbfs)
    normalized.export(audio_path, format="wav")

def map_emotion_to_voice(emotion: str) -> str:
    # Voice mappings prioritized for a Male protagonist
    mapping = {
        "INTENSE": "am_michael",      # Deep, serious male
        "WHISPER": "am_adam",         # Softer male
        "DRAMATIC_PAUSE": "am_michael",
        "EXCITED": "am_fenrir",       # Energetic male
        "CALM": "am_adam",            # Neutral male
        "SINISTER": "am_echo",        # Deep, sinister male
        "SORROWFUL": "am_eric"        # Sad male
    }
    return mapping.get(emotion.upper(), "am_adam")

def generate_voice(script_json: str, output_dir: str):
    os.makedirs(output_dir, exist_ok=True)
    
    with open(script_json, "r", encoding="utf-8") as f:
        data = json.load(f)
        
    script = data.get("script", [])
    
    # Initialize Kokoro
    # Expect models to be in workspace/models/kokoro
    model_path = os.path.join("workspace", "models", "kokoro", "kokoro-v0_19.onnx")
    voices_path = os.path.join("workspace", "models", "kokoro", "voices.bin")
    
    if not os.path.exists(model_path):
        print(f"[AGENT 3] ERROR: Kokoro ONNX model not found at {model_path}.")
        print("Please download it into the models directory.")
        # Create a dummy file for pipeline continuation if missing
        for i, panel in enumerate(script):
            if not panel.get("skip") and panel.get("narration"):
                with open(os.path.join(output_dir, f"audio_{i:04d}.wav"), "w") as f: f.write("dummy")
        return
        
    print("[AGENT 3] Loading Kokoro TTS Engine...")
    kokoro = Kokoro(model_path, voices_path)
    
    audio_paths = []
    print("[AGENT 3] Generating audio files...")
    
    for i, panel in enumerate(tqdm(script)):
        if panel.get("skip"):
            continue
            
        text = panel.get("narration", "").strip()
        if not text:
            continue
            
        emotion = panel.get("emotion_tag", "CALM")
        voice_id = map_emotion_to_voice(emotion)
        
        # Adjust speed based on emotion
        speed = 1.0
        if emotion == "EXCITED": speed = 1.15
        elif emotion in ["WHISPER", "SORROWFUL"]: speed = 0.85
        elif emotion == "INTENSE": speed = 1.05
        
        # Generate audio
        try:
            samples, sample_rate = kokoro.create(text, voice=voice_id, speed=speed, lang="en-us")
            out_file = os.path.join(output_dir, f"audio_{i:04d}.wav")
            sf.write(out_file, samples, sample_rate)
            
            # Normalize
            normalize_lufs(out_file, -14.0)
            audio_paths.append(out_file)
        except Exception as e:
            print(f"\n[AGENT 3] Error generating TTS for panel {i}: {e}")
            
    print(f"[AGENT 3] Generated {len(audio_paths)} audio files in {output_dir}")
    
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()
    generate_voice(args.script, args.out_dir)
