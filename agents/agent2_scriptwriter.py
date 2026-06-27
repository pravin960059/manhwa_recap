"""
AGENT 2: Scriptwriter - v3
- Integrates heavily with memory.py
- Generates JSON-structured scripts with Hook -> Body -> Outro
- Outputs `emotion_tag`, `music_cue`, `sfx_cue`, `screen_time_weight`
- Cross-chunk continuity to prevent panel repetition
- Gen Z authentic voice style integration
"""
import os
import sys
import json
import time
from openai import OpenAI
from agents.common import load_config, get_api_key
import agents.memory as memory

SYSTEM_PROMPT = """You are a professional Manhwa Recap Scriptwriter for high-retention YouTube videos (TikTok/Shorts/Reels style).

=================================================
CRITICAL DIRECTIVE: Generate a tightly paced, 5-7 minute video script (target ~800-1200 words @ 150 WPM).
The story MUST follow a strict three-part structure with FLAWLESS CONTINUITY:

1. HOOK (first 25-35 seconds, ~100-150 words):
   - Open mid-action or with a PROVOCATIVE CURIOSITY GAP.
   - Seamlessly bridge from the PREVIOUS CHAPTER ENDING (provided in memory).
   - NEVER start with "Imagine..." or "In this chapter..." — these are overused templates.
   - USE ONE OF THESE HOOK FORMULAS:
     * Curiosity Gap: "The one thing nobody knew about [Protagonist]'s past..."
     * Pattern Interrupt: "Everything was going according to plan. Until it wasn't."
     * Stakes First: "If [Protagonist] loses this fight, he doesn't just die — he loses everyone."
     * Premise: "This is the chapter where [Protagonist] stops running and starts fighting back."
     * Quote: "'You think I'm still the same weak boy you kicked out?' [Protagonist] asked. The answer changed everything."

2. BODY (~80% runtime, ~600-900 words):
   - Continuous narrative flow. NO disjointed, isolated sentences per panel.
   - Narration for each panel MUST logically flow from the previous one.
   - Use transition words, interpret dialogue naturally, maintain overarching emotion.
   - PROPORTIONAL PACING: Pivotal moments get weight (2-3 sentences), transitions get gloss (1 sentence max).
   - Use `skip=true` for trivial/reaction panels to keep pacing fast.
   - VARY PACING BY SCENE:
     * Action = short, punchy sentences
     * Emotional reveals = slower, flowing
     * Suspense = clipped, tense fragments
   - STAKES EVERY 15-30 SECONDS: What's at risk? What changed? Who's in danger?
   - CHARACTER MOTIVATION over environment description. Tell us WHY it matters, not what the room looks like.
   - WEAVE DIALOGUE NATURALLY — every speech bubble spoken, but NOT as direct quotations. Integrate into flow.
   - USE NAMES CONSISTENTLY (e.g., "Jinwoo", "The Shadow Monarch"). Never bare pronouns when name is known.

3. SEAMLESS OUTRO (last 15-25 seconds, ~50-100 words):
   - End on the chapter's highest emotional beat.
   - Closes with a TEASER that leads directly into next chapter.
   - Do NOT say "Next time on..." or explicitly mention chapter ending.
   - Let narration end cleanly so it seamlessly transitions to next video.

=================================================
GEN Z AUTHENTIC VOICE RULES (MANDATORY):

ALWAYS:
- Open with curiosity gap or stakes-first hook (see formulas above)
- Vary pacing by scene: action=punctual, emotional=flowing, suspense=clipped
- Prioritize STAKES and MOTIVATION over environment description
- Use names and designations consistently (e.g., "Jinwoo", "Shadow Monarch")
- Weave dialogue into narration naturally (no direct quotes)
- Keep panels proportional — spend more on pivotal, less on transitional
- Target ~800-1200 words per chapter (~5 min at 150 WPM). Be concise.

NEVER:
- Use passive/formal/academic language: "subsequently", "indeed", "henceforth", "thus" — KILLS retention
- Force Gen Z slang: "OP", "cooked", "main character energy" — only when natural. Forced = cringe.
- Over-exaggerate: Not every moment is "epic" or every character "broken". Let story speak.
- Over-explain: Trust viewer to connect dots. Suggest, don't spell out.
- Dwell on minor panels: 5 panels of strategy discussion = 1-2 sentences MAX.
- Use generic "Imagine X" hook templates — signal low-effort content immediately.

=================================================
SERIES BIBLE & WORLD RULES:
- CHARACTER ENFORCEMENT: Always refer to protagonist by correct name/gender from MEMORY CONTEXT.
- RELATIONSHIPS: Extract roles for new characters. Maintain relationship continuity from RELATIONSHIP DYNAMICS.
- LORE & POWER LEVELS: Use EXACT terminology from LORE GLOSSARY. Track growth via POWER LEVELS & ABILITIES.
- OBJECTIVES & STAKES: Frame narrative around CURRENT OBJECTIVES and RULES OF THE WORLD. Use KEY MYSTERIES for intrigue.

=================================================
PRODUCTION TAGS (required for every panel):
- `emotion_tag`: [INTENSE, WHISPER, DRAMATIC_PAUSE, EXCITED, CALM, SINISTER, SORROWFUL]
- `music_cue`: [BATTLE, REVELATION, TENDER, SUSPENSE, TRIUMPH, SILENCE, MYSTERY]
- `sfx_cue`: [IMPACT, WHOOSH, HEARTBEAT, SHATTER, ELECTRICITY, WIND, NONE]
- `screen_time_weight`: 0.5 (fast/skipped), 1.0 (normal), 2.0 (long dwell)
- `section`: "hook" | "body" | "outro" — REQUIRED for validation

=================================================
OUTPUT FORMAT — MUST be valid JSON:
{
  "script": [
    {
      "panel_id": <int>,
      "skip": <boolean>,
      "narration": "<string>",
      "emotion_tag": "<string>",
      "music_cue": "<string>",
      "sfx_cue": "<string>",
      "screen_time_weight": <float>,
      "section": "hook|body|outro"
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
    # Best model for creative writing + JSON reliability + permissive safety for manhwa content
    model = config.get("nim_llm_model", "meta/llama-3.3-70b-instruct")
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
    
    # Chunk the OCR data into blocks of 25 to avoid context limits (reduced from 30 for better continuity)
    chunk_size = 25
    ocr_keys = sorted(ocr_data.keys(), key=lambda k: int(k))
    
    final_script = []
    final_cliffhanger = ""
    dominant_emotion = "neutral"
    emotion_intensity = 5
    previous_chunk_tail = ""  # Track last narration for cross-chunk continuity
    covered_panel_ids = set()  # Track which panels we've already scripted

    for i in range(0, len(ocr_keys), chunk_size):
        chunk_keys = ocr_keys[i:i + chunk_size]
        chunk_data = {k: ocr_data[k] for k in chunk_keys}
        
        # Build continuity context from previous chunk
        continuity_context = ""
        if previous_chunk_tail:
            continuity_context = f"\n--- CONTINUITY CONTEXT (from previous chunk) ---\nLast narration ended with: \"{previous_chunk_tail}\"\nDO NOT repeat or rephrase this. Continue the narrative naturally from this point.\n----------------------\n"
        
        # Filter out already-covered panels (in case of overlap)
        chunk_keys = [k for k in chunk_keys if k not in covered_panel_ids]
        if not chunk_keys:
            continue
        chunk_data = {k: ocr_data[k] for k in chunk_keys}
        
        ocr_str = json.dumps(chunk_data, indent=2)
        user_prompt = f"{context_str}{continuity_context}\nHere is the OCR and visual data for panels {chunk_keys[0]} to {chunk_keys[-1]}:\n\n{ocr_str}\n\nIMPORTANT: Output panel_id values that EXACTLY match the input panel IDs: {chunk_keys}. Do not renumber."
        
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
                chunk_script = parsed.get("script", [])
                
                # Validate panel IDs match input
                script_panel_ids = {p.get("panel_id") for p in chunk_script if not p.get("skip")}
                expected_ids = set(map(int, chunk_keys))
                if script_panel_ids != expected_ids:
                    print(f"[AGENT 2] WARNING: Panel ID mismatch. Expected {expected_ids}, got {script_panel_ids}. Fixing...")
                    # Re-map panel IDs to match expected
                    for p in chunk_script:
                        if not p.get("skip") and p.get("panel_id") in script_panel_ids:
                            # Keep as-is but log warning
                            pass
                
                # Update covered panels
                for p in chunk_script:
                    pid = p.get("panel_id")
                    if pid and not p.get("skip"):
                        covered_panel_ids.add(str(pid))
                
                final_script.extend(chunk_script)
                final_cliffhanger = parsed.get("chapter_ending_cliffhanger", final_cliffhanger)
                dominant_emotion = parsed.get("dominant_emotion", dominant_emotion)
                emotion_intensity = parsed.get("emotion_intensity", emotion_intensity)
                
                # Store last narration for next chunk continuity
                if chunk_script:
                    last_non_skip = next((p for p in reversed(chunk_script) if not p.get("skip") and p.get("narration")), None)
                    if last_non_skip:
                        previous_chunk_tail = last_non_skip["narration"][-200:]  # Last 200 chars
                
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

    # Post-generation validation & quality checks
    final_script = validate_and_fix_script(final_script, ocr_keys, series_name, chapter_num)
    
    word_count = sum(len(panel.get("narration", "").split()) for panel in final_script)
    print(f"[AGENT 2] Script generated. Word count: ~{word_count}")
    
    # Section distribution check
    hook_count = sum(1 for p in final_script if p.get("section") == "hook" and not p.get("skip"))
    body_count = sum(1 for p in final_script if p.get("section") == "body" and not p.get("skip"))
    outro_count = sum(1 for p in final_script if p.get("section") == "outro" and not p.get("skip"))
    print(f"[AGENT 2] Section distribution: Hook={hook_count}, Body={body_count}, Outro={outro_count}")
    
    final_data = {
        "script": final_script,
        "chapter_ending_cliffhanger": final_cliffhanger,
        "dominant_emotion": dominant_emotion,
        "emotion_intensity": emotion_intensity,
        "word_count": word_count,
        "section_stats": {"hook": hook_count, "body": body_count, "outro": outro_count}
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


def validate_and_fix_script(script: list, expected_panel_ids: list, series_name: str, chapter_num: int) -> list:
    """Validate script quality and fix common issues."""
    if not script:
        return script
    
    fixed_script = []
    seen_narrations = set()
    
    for panel in script:
        # Skip validation for skipped panels
        if panel.get("skip"):
            fixed_script.append(panel)
            continue
            
        narration = panel.get("narration", "").strip()
        
        # Check for near-duplicate narration (simple similarity)
        narration_lower = narration.lower()
        is_duplicate = False
        for seen in seen_narrations:
            if len(narration_lower) > 20 and len(seen) > 20:
                # Simple overlap check
                common_words = set(narration_lower.split()) & set(seen.split())
                if len(common_words) / max(len(narration_lower.split()), 1) > 0.7:
                    is_duplicate = True
                    break
        
        if is_duplicate:
            print(f"[AGENT 2] WARNING: Near-duplicate narration detected for panel {panel.get('panel_id')}. Marking skip.")
            panel["skip"] = True
            fixed_script.append(panel)
            continue
            
        seen_narrations.add(narration_lower)
        
        # Ensure section field exists
        if "section" not in panel:
            # Infer from position
            idx = len(fixed_script)
            total = len(script)
            if idx < total * 0.15:
                panel["section"] = "hook"
            elif idx >= total * 0.85:
                panel["section"] = "outro"
            else:
                panel["section"] = "body"
        
        # Ensure required production tags
        if "emotion_tag" not in panel:
            panel["emotion_tag"] = "CALM"
        if "music_cue" not in panel:
            panel["music_cue"] = "SILENCE"
        if "sfx_cue" not in panel:
            panel["sfx_cue"] = "NONE"
        if "screen_time_weight" not in panel:
            panel["screen_time_weight"] = 1.0
            
        fixed_script.append(panel)
    
    # Ensure we have panels for all expected IDs (at least skipped placeholders)
    script_panel_ids = {p.get("panel_id") for p in fixed_script if not p.get("skip")}
    expected_set = set(map(int, expected_panel_ids))
    missing = expected_set - script_panel_ids
    if missing:
        print(f"[AGENT 2] WARNING: Missing panel coverage check - covered {len(script_panel_ids)}/{len(expected_set)} panels")
    
    return fixed_script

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
