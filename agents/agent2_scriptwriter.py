"""
AGENT 2: Scriptwriter - v2
- Integrates heavily with memory.py
- Generates JSON-structured scripts with Hook -> Body -> Outro
- Outputs `emotion_tag`, `music_cue`, `sfx_cue`, `screen_time_weight`
"""
import os
import sys
import json
import time
from openai import OpenAI
from agents.common import load_config, get_api_key
import agents.memory as memory

SYSTEM_PROMPT = """You are a professional Manhwa Recap Scriptwriter for high-retention YouTube videos.

CRITICAL DIRECTIVE: You MUST generate a tightly paced, 5-7 minute video script (target ~700-850 words).
The story must follow a strict three-part structure with FLAWLESS CONTINUITY:
1. HOOK: Open mid-action or with a provocative curiosity gap. Seamlessly bridge the gap from the PREVIOUS CHAPTER ENDING. Do NOT start with a boring recap.
2. BODY: Continuous narrative flow. Do NOT write disjointed, isolated sentences for each panel. The narration for a panel MUST logically flow from the previous one, maintaining momentum. Use transition words, interpret the dialogue naturally, and maintain the overarching emotion of the scene. Use `skip=true` for trivial/reaction panels to keep pacing fast.
3. SEAMLESS OUTRO: The final panels must end on a suspenseful beat that leads directly into the next chapter. Do NOT say "Next time on..." or explicitly mention the chapter ending. Just let the narration end cleanly so it seamlessly transitions into the next video.

SERIES BIBLE & WORLD RULES:
- CHARACTER ENFORCEMENT: Always refer to the protagonist by their correct name and gender as provided in the MEMORY CONTEXT. If the protagonist is Shirone (Male), always use "Shirone" and male pronouns, even if he is currently a baby.
- RELATIONSHIPS: If a new character is introduced as a relative, friend, or subordinate, extract their role. Maintain character relationship continuity based on RELATIONSHIP DYNAMICS.
- LORE & POWER LEVELS: Use the exact terminology from the LORE GLOSSARY. Track the protagonist's growth using the POWER LEVELS & ABILITIES memory. Do not hallucinate generic magic terms if specific ones are provided.
- OBJECTIVES & STAKES: Always frame the narrative around the protagonist's CURRENT OBJECTIVES and the RULES OF THE WORLD. Use KEY MYSTERIES to build intrigue during slow moments.

PRODUCTION TAGS:
- `emotion_tag`: Must be one of [INTENSE, WHISPER, DRAMATIC_PAUSE, EXCITED, CALM, SINISTER, SORROWFUL].
- `music_cue`: Must be one of [BATTLE, REVELATION, TENDER, SUSPENSE, TRIUMPH, SILENCE, MYSTERY].
- `sfx_cue`: Must be one of [IMPACT, WHOOSH, HEARTBEAT, SHATTER, ELECTRICITY, WIND, NONE].
- `screen_time_weight`: Multiplier (0.5 for fast/skipped, 1.0 normal, 2.0 long dwell).

You MUST output valid JSON conforming to the following structure:
{
  "script": [
    {
      "panel_id": <int>,
      "skip": <boolean>,
      "narration": "<string>",
      "emotion_tag": "<string>",
      "music_cue": "<string>",
      "sfx_cue": "<string>",
      "screen_time_weight": <float>
    }
  ],
  "chapter_ending_cliffhanger": "<string summarizing the cliffhanger>",
  "dominant_emotion": "<string>",
  "emotion_intensity": <int 1-10>
}
"""

def generate_script(ocr_file: str, series_name: str, chapter_num: int, output_json: str, output_txt: str):
    config = load_config()
    api_key = get_api_key(config)
    if not api_key:
        print("[AGENT 2] ERROR: No NIM API Key found.")
        sys.exit(1)

    base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
    model = config.get("nim_llm_model", "meta/llama-3.3-70b-instruct") # Using 70B for better JSON formatting
    client = OpenAI(base_url=base_url, api_key=api_key)

    with open(ocr_file, "r", encoding="utf-8") as f:
        ocr_raw = json.load(f)

    # Normalize: agent1 outputs a list, convert to dict keyed by panel_id
    if isinstance(ocr_raw, list):
        ocr_data = {str(p.get("panel_id", i+1)): p for i, p in enumerate(ocr_raw)}
    else:
        ocr_data = ocr_raw

    # Get memory context
    mem_ctx = memory.get_context_for_chapter(series_name, chapter_num)
    chars = memory.get_character_catalog(series_name)
    
    context_str = f"--- MEMORY CONTEXT ---\n"
    context_str += f"Global Synopsis: {mem_ctx.get('global_synopsis', '')}\n"
    context_str += f"Previous Chapter Ending: {mem_ctx.get('last_cliffhanger', 'None (Start of Series)')}\n"
    context_str += "Active Plot Threads:\n"
    for pt in mem_ctx.get("active_plot_threads", []):
        context_str += f"- {pt.get('description')} ({pt.get('status')})\n"
    context_str += "Known Characters:\n"
    for name, info in chars.items():
        role = info.get('role', 'Unknown')
        gender = info.get('gender', 'Unknown')
        rels = json.dumps(info.get('relationships', {}))
        context_str += f"- {name} (Role: {role}, Gender: {gender}, Status: {info.get('current_status', 'Unknown')}): {info.get('appearance_description', '')}. Relationships: {rels}\n"
    
    # Factions
    mem_full = memory.load_memory(series_name)
    factions = mem_full.get("factions_catalog", {})
    if factions:
        context_str += "Known Factions/Groups:\n"
        for fname, finfo in factions.items():
            context_str += f"- {fname}: {finfo.get('description', '')}\n"
            
    # Expanded Lore Context
    context_str += memory.get_expanded_context(series_name) + "\n"
    context_str += "----------------------\n\n"
    
    # Chunk the OCR data into blocks of 30 to avoid context limits
    chunk_size = 30
    ocr_keys = sorted(ocr_data.keys(), key=lambda k: int(k))
    
    final_script = []
    final_cliffhanger = ""
    dominant_emotion = "neutral"
    emotion_intensity = 5

    for i in range(0, len(ocr_keys), chunk_size):
        chunk_keys = ocr_keys[i:i + chunk_size]
        chunk_data = {k: ocr_data[k] for k in chunk_keys}
        
        ocr_str = json.dumps(chunk_data, indent=2)
        user_prompt = f"{context_str}\nHere is the OCR and visual data for panels {chunk_keys[0]} to {chunk_keys[-1]}:\n\n{ocr_str}"
        
        print(f"[AGENT 2] Sending prompt to NIM LLM for panels {chunk_keys[0]} to {chunk_keys[-1]}...")
        
        success = False
        for attempt in range(3):
            try:
                response = client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt}
                    ],
                    max_tokens=4096,
                    temperature=0.3
                )
                
                content = response.choices[0].message.content.strip()
                import re
                json_match = re.search(r'\{[\s\S]*\}', content)
                if json_match:
                    content = json_match.group(0)
                else:
                    content = content.replace("```json", "").replace("```", "").strip()
                    
                parsed = json.loads(content)
                final_script.extend(parsed.get("script", []))
                final_cliffhanger = parsed.get("chapter_ending_cliffhanger", final_cliffhanger)
                dominant_emotion = parsed.get("dominant_emotion", dominant_emotion)
                emotion_intensity = parsed.get("emotion_intensity", emotion_intensity)
                success = True
                time.sleep(2) # Prevent NIM rate limits
                break
            except Exception as e:
                print(f"[AGENT 2] Chunk {i} attempt {attempt+1} failed: {e}")
                print(f"[AGENT 2] Response content was: {content[:200]}...")
                time.sleep(5)
                
        if not success:
            print(f"[AGENT 2] Failed to generate script for chunk {i}. Aborting.")
            import sys
            sys.exit(1)

    word_count = sum(len(panel.get("narration", "").split()) for panel in final_script)
    print(f"[AGENT 2] Script generated. Word count: ~{word_count}")
    
    final_data = {
        "script": final_script,
        "chapter_ending_cliffhanger": final_cliffhanger,
        "dominant_emotion": dominant_emotion,
        "emotion_intensity": emotion_intensity
    }
    
    with open(output_json, "w", encoding="utf-8") as f:
        json.dump(final_data, f, indent=2)
        
    txt_lines = []
    for p in final_script:
        if not p.get("skip"):
            txt_lines.append(f"[{p.get('emotion_tag', 'CALM')}] {p.get('narration', '')}")
    with open(output_txt, "w", encoding="utf-8") as f:
        f.write("\n\n".join(txt_lines))
        
    print(f"[AGENT 2] Saved script to {output_json} and {output_txt}")
    
    # Update memory with the ending cliffhanger
    memory.update_chapter(series_name, chapter_num, {
        "chapter_ending": final_cliffhanger,
        "emotion": {
            "dominant_emotion": dominant_emotion,
            "intensity": emotion_intensity
        }
    })
    return True

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--ocr", required=True)
    parser.add_argument("--series", required=True)
    parser.add_argument("--chapter", type=int, required=True)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-txt", required=True)
    args = parser.parse_args()
    generate_script(args.ocr, args.series, args.chapter, args.out_json, args.out_txt)
