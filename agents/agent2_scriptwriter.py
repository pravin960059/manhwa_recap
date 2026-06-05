"""
AGENT 2: NVIDIA NIM LLM Script Generator
- Reads raw OCR text
- Sends to NVIDIA NIM LLM with a cinematic narration prompt
- Outputs: workspace/final_script.txt
"""

import json
from openai import OpenAI
from pathlib import Path

def load_config():
    with open("config/settings.json") as f:
        return json.load(f)

SYSTEM_PROMPT = """You are a professional YouTube Manhwa narrator and scriptwriter.
Your job is to transform raw, fragmented comic book dialogue into a smooth, 
cinematic third-person narration script for a YouTube video.

RULES:
1. Convert all dialogue/text into flowing third-person narration
2. Start with a POWERFUL hook that makes viewers stay (first 10 seconds are critical)
3. Use dramatic pacing — short punchy sentences during action, longer ones for drama
4. Add world-building descriptions between dialogue panels
5. End each section with a cliffhanger or suspense beat
6. Write ONLY the narration text — no stage directions, no timestamps, no labels
7. Aim for 800-1200 words total (yields 5-8 minutes of video)
8. Make it feel like an audiobook, not a comic book summary"""

def run(ocr_file: str = "workspace/ocr_raw.txt", output_file: str = "workspace/final_script.txt"):
    print("[AGENT 2] Generating script with NVIDIA NIM LLM...")
    
    config = load_config()
    
    with open(ocr_file, "r", encoding="utf-8") as f:
        raw_text = f.read()
    
    api_key = config.get("nim_api_key")
    if not api_key or api_key == "YOUR_NVIDIA_NIM_API_KEY_HERE":
        import os
        api_key = os.environ.get("NVIDIA_API_KEY") or os.environ.get("NIM_API_KEY")
        
    if not api_key:
        raise ValueError("NVIDIA NIM API key is missing or not configured in settings.json or environment variables.")
        
    client = OpenAI(
        base_url=config["nim_base_url"],
        api_key=api_key
    )
    
    user_prompt = f"""Transform this raw manhwa panel dialogue into a cinematic narration script:

---RAW DIALOGUE---
{raw_text}
---END---

Write the complete narration script now. Start with a strong hook."""
    
    import time
    max_retries = 3
    for attempt in range(max_retries):
        try:
            response = client.chat.completions.create(
                model=config["nim_llm_model"],
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.8,
                max_tokens=2000,
                timeout=60.0
            )
            script = response.choices[0].message.content.strip()
            break
        except Exception as e:
            if attempt == max_retries - 1:
                raise e
            print(f"\n[AGENT 2] API call failed ({e}). Retrying in 5 seconds (attempt {attempt + 2}/{max_retries})...")
            time.sleep(5)
    
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(script)
    
    print(f"[AGENT 2] Script generated — {len(script.split())} words → {output_file}")
    return output_file

if __name__ == "__main__":
    run()
