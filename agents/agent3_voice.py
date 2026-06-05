"""
AGENT 3: Text-to-Speech Voice Generator
- Primary: Edge-TTS (Microsoft, completely free, high quality)
- Outputs: workspace/narration.mp3
"""

import asyncio
import edge_tts
import json
import os

def load_config():
    with open("config/settings.json") as f:
        return json.load(f)

async def generate_voice_async(text: str, voice: str, output_path: str):
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(output_path)

def run(script_file: str = "workspace/final_script.txt", output_file: str = "workspace/narration.mp3"):
    print("[AGENT 3] Generating voice narration...")
    
    config = load_config()
    
    with open(script_file, "r", encoding="utf-8") as f:
        script_text = f.read()
    
    voice = config.get("edge_tts_voice", "en-US-GuyNeural")
    
    # Ensure parent directories exist
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    
    asyncio.run(generate_voice_async(script_text, voice, output_file))
    
    print(f"[AGENT 3] Voice generated → {output_file}")
    return output_file

if __name__ == "__main__":
    run()
