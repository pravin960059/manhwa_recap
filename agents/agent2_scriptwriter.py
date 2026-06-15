"""AGENT 2: Scriptwriter
Generates panel-by-panel script using NVIDIA NIM function calling for structured output.
Outputs final_script.json (structured) + final_script.txt (legacy [PANEL X] format).
Features: character name extraction, per-panel tone, recap/precap, skip detection.
"""

import os
import json
import argparse
import time
from openai import OpenAI
from agents import memory
from agents.common import load_config, get_workspace_dir
from agents.manhwa_mcp_tools import get_script_generation_tools

SYSTEM_PROMPT = """You are a professional Manhwa Recap Scriptwriter for high-retention YouTube videos (~5 min narration = ~800-1200 words).

Your task is to transform raw OCR dialogue and VLM visual descriptions into a tight, engaging panel-by-panel narrative that maximizes retention through tension, stakes, and authentic storytelling.

CRITICAL RULES:
1. HOOK must create a curiosity gap or stakes-first opener. Examples: "The moment he realized his own guild betrayed him..." or "Three things happened this chapter that change everything." Avoid generic 'Imagine X' templates. The first 3 seconds decide if they watch.

2. VISUAL GROUNDING: Use the provided Visual Actions to describe the scene accurately and prevent hallucinations. If the visual action shows a character shocked, describe their emotion and impact. NEVER write actions that contradict the visual descriptions.

3. PACK every panel with signal — no filler. Each sentence must advance understanding, build tension, or reveal character. 1-3 sentences per panel. Prioritize stakes, motivation, and consequence over generic environment description.

4. USE character names and designations consistently (e.g. "Commander Arthur", "The Regressor"). Never use bare pronouns.

5. INTEGRATE dialogue naturally into the narration — every speech bubble, thought bubble, and text bubble must be spoken, but woven into the flow, not just quoted.

6. AUTHENTIC conversational third-person voice. Natural Gen Z cadence — like a sharp friend explaining something interesting. Use slang sparingly — only when it fits the moment naturally. Never force it.

7. VARY pacing by scene — fast/short for action, slower/flowing for dramatic moments, tense for suspense. Short punchy sentences for high energy, longer sentences for emotional weight.

8. PROPORTIONAL coverage — spend more narration on pivotal panels, less on transitional ones. Not every panel needs equal weight.

9. NO over-exaggeration — don't call every moment "epic" or every character "OP". Let the story speak for itself. Trust the viewer to connect dots.

10. NO over-explaining — suggest, don't spell out. Viewers are smart.

11. For recap/credit/staff/subscribe/discord panels: set skip=true with skip_reason explaining why.

12. NEVER use ordinal-only character names like "The Second", "The Fourth", "The First". Extract and use real names from the OCR text (e.g. "Commander Arthur", "Vice Baron Vincento"). If OCR is garbled, infer the best name from context.

TARGET: ~800-1200 words total (~5 min at 150 WPM). Be concise. Every word earns its place.

Your output MUST call the generate_manhwa_recap_script function with all required fields."""


def call_nim_with_tool(client, model, messages, tools, max_tokens=8192, timeout=900.0):
    """Call NIM LLM with function calling and return parsed tool call arguments."""
    response = client.chat.completions.create(
        model=model,
        messages=messages,
        tools=tools,
        tool_choice="required",
        temperature=0.7,
        max_tokens=max_tokens,
        timeout=timeout
    )
    msg = response.choices[0].message

    tool_call = None
    if msg.tool_calls and len(msg.tool_calls) > 0:
        tool_call = msg.tool_calls[0]
    else:
        content = msg.content
        if content is None:
            reasoning = getattr(msg, 'reasoning', None) or getattr(msg, 'reasoning_content', None)
            if reasoning:
                content = reasoning
        raise ValueError(f"LLM did not call the required function. Raw content: {content[:300] if content else 'None'}")

    try:
        args = json.loads(tool_call.function.arguments)
    except json.JSONDecodeError:
        raise ValueError(f"Failed to parse tool call arguments: {tool_call.function.arguments[:500]}")

    return args


def merge_scripts(existing, incoming):
    """Merge two script dicts (for batched chapters). Keeps first hook/precap, merges panels."""
    if not existing:
        return incoming
    merged = dict(existing)
    merged.setdefault("panel_map", {})
    incoming.setdefault("panel_map", {})

    merged_panels = existing.get("panels", [])
    merged_panel_map = {}
    for p in merged_panels:
        merged_panel_map[p["panel_number"]] = p

    for p in incoming.get("panels", []):
        pn = p["panel_number"]
        if pn not in merged_panel_map:
            merged_panel_map[pn] = p
            merged_panels.append(p)

    merged["panels"] = sorted(merged_panels, key=lambda x: x["panel_number"])
    return merged


def run(ocr_file=None, output_file=None, project="default", chapters="all", from_chapter=1, style="narrative", hook="auto"):
    print("[AGENT 2] Starting script generation with NIM function calling...")

    config = load_config()
    proj_dir = get_workspace_dir()

    if not ocr_file:
        ocr_file = os.path.join(proj_dir, "ocr_raw.txt")
    if not output_file:
        output_file = os.path.join(proj_dir, "final_script.txt")

    # Derive chapter directory from the output file to support standalone runs
    chap_dir = os.path.dirname(output_file)
    json_output = os.path.join(chap_dir, "final_script.json")
    metadata_path = os.path.join(chap_dir, "panel_metadata.json")

    script_exists = os.path.exists(output_file) and os.path.getsize(output_file) > 10
    json_exists = os.path.exists(json_output) and os.path.getsize(json_output) > 10
    if script_exists and json_exists:
        print(f"[AGENT 2] Scripts already generated. Skipping.")
        return output_file

    if not os.path.exists(ocr_file):
        print(f"[AGENT 2] ERROR: OCR file not found at {ocr_file}")
        return None

    with open(ocr_file, "r", encoding="utf-8") as f:
        ocr_text = f.read().strip()

    if not ocr_text:
        print("[AGENT 2] Warning: OCR text is empty.")
        with open(output_file, "w", encoding="utf-8") as f:
            f.write("")
        with open(json_output, "w", encoding="utf-8") as f:
            json.dump({"hook": "", "panels": [], "characters": []}, f, indent=2)
        return output_file

    # Load memory & character context
    project_mem = memory.load_memory()
    ch_num = config.get("active_chapter", 1)

    ocr_lines = []
    for line in ocr_text.splitlines():
        if line.strip():
            parts = line.split("]", 1)
            raw_text = parts[1].strip() if len(parts) > 1 else line.strip()
            
            # Default values
            dialogue_text = raw_text
            visual_desc = ""
            
            # Parse new format: "Dialogue: ... | Visual Description: ..."
            if "Dialogue:" in raw_text and "Visual Description:" in raw_text:
                try:
                    diag_part, desc_part = raw_text.split("| Visual Description:", 1)
                    dialogue_text = diag_part.replace("Dialogue:", "").strip()
                    visual_desc = desc_part.strip()
                except Exception:
                    pass
            
            # Identify speaker from dialogue_text
            speaker = "Narrator"
            if ":" in dialogue_text:
                sp, tx = dialogue_text.split(":", 1)
                sp_clean = sp.strip().lower()
                non_speakers = ["phew", "ah", "oh", "ugh", "sigh", "wait", "stop", "no", "yes", "grr", "pant", "gasp", "cough"]
                if len(sp.strip()) < 20 and sp_clean not in non_speakers:
                    speaker = sp.strip()
                    dialogue_text = tx.strip()
                    
            ocr_lines.append({
                "text": dialogue_text,
                "speaker": speaker,
                "visual": visual_desc
            })

    memory.update_characters(project_mem, ocr_lines, ch_num)
    character_context = memory.build_character_context(project_mem, ch_num)

    # Setup NIM client
    api_key = os.environ.get("NIM_API_KEY") or os.environ.get("NVIDIA_API_KEY") or config.get("nim_api_key")
    if not api_key or api_key == "YOUR_NVIDIA_NIM_API_KEY_HERE":
        raise ValueError("NVIDIA NIM API key is missing. Set NIM_API_KEY in environment or settings.json.")

    client = OpenAI(
        base_url=config.get("nim_base_url", "https://integrate.api.nvidia.com/v1"),
        api_key=api_key
    )

    model = config.get("nim_llm_model", "nvidia/llama-3.3-nemotron-super-49b-v1.5")
    fallback_model = config.get("nim_llm_model_fallback", "nvidia/nemotron-4-340b-instruct")

    # Parse OCR into panel lines
    panel_lines = [l for l in ocr_text.strip().split("\n") if l.strip()]
    BATCH_SIZE = 20

    print(f"[AGENT 2] Calling model: {model} ({len(panel_lines)} panels)")
    active_model = model
    max_retries = 5
    merged_script = None

    # Process in batches
    for batch_start in range(0, len(panel_lines), BATCH_SIZE):
        batch_end = min(batch_start + BATCH_SIZE, len(panel_lines))
        batch_lines = panel_lines[batch_start:batch_end]
        
        # Format each line into structured visual action + dialogue for the LLM prompt
        batch_snippets = []
        for line in batch_lines:
            if line.strip():
                parts = line.split("]", 1)
                pid = parts[0].replace("[", "").strip()
                raw_text = parts[1].strip() if len(parts) > 1 else line.strip()
                
                dialogue_text = raw_text
                visual_desc = ""
                if "Dialogue:" in raw_text and "Visual Description:" in raw_text:
                    try:
                        diag_part, desc_part = raw_text.split("| Visual Description:", 1)
                        dialogue_text = diag_part.replace("Dialogue:", "").strip()
                        visual_desc = desc_part.strip()
                    except Exception:
                        pass
                
                snippet = f"[{pid}]\n"
                if visual_desc:
                    snippet += f"Visual Action: {visual_desc}\n"
                if dialogue_text:
                    snippet += f"Dialogue/Text: {dialogue_text}\n"
                else:
                    snippet += "Dialogue/Text: (No text in this panel)\n"
                batch_snippets.append(snippet)
        
        batch_text = "\n".join(batch_snippets)
        batch_panel_ids = [batch_start + 1, batch_end]  # 1-indexed

        prev_context = ""
        if merged_script and merged_script.get("panels"):
            last_panels = merged_script["panels"][-3:]
            prev_snippets = []
            for lp in last_panels:
                prev_snippets.append(f"Panel {lp['panel_number']}: {lp['narration_text'][:200]}")
            prev_context = "\n".join(prev_snippets)

        is_first = batch_start == 0
        include_chars = is_first

        batch_prompt = f"""{character_context}

---PANEL DATA (Panels {batch_panel_ids[0]}-{batch_panel_ids[1]})---
{batch_text}
---END---

{'This is the FIRST batch. Generate the hook + full panel script + character list.' if is_first else f'CONTINUING from previous panels:\n{prev_context}\n\nGenerate panels {batch_panel_ids[0]}-{batch_panel_ids[1]} only. Do NOT repeat previous panels. Do NOT regenerate characters.'}"""

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": batch_prompt}
        ]

        for attempt in range(max_retries):
            try:
                args = call_nim_with_tool(
                    client, active_model, messages,
                    get_script_generation_tools(),
                    max_tokens=8192,
                    timeout=900.0
                )
                incoming_script = {
                    "hook": args.get("hook", ""),
                    "hook_style": args.get("hook_style", ""),
                    "story_overview": args.get("story_overview", ""),
                    "chapter_summary": args.get("chapter_summary", ""),
                    "next_chapter_hook": args.get("next_chapter_hook", ""),
                    "panels": args.get("panels", []),
                    "characters": args.get("characters", []),
                }
                merged_script = merge_scripts(merged_script, incoming_script)
                break
            except Exception as e:
                if attempt == max_retries - 1:
                    if active_model != fallback_model and fallback_model:
                        print(f"[AGENT 2] Primary model exhausted. Switching to fallback: {fallback_model}")
                        active_model = fallback_model
                        attempt = -1
                        max_retries = 3
                        time.sleep(5)
                        continue
                    raise e
                print(f"[AGENT 2] API call failed ({e}). Retrying in 15s (attempt {attempt + 2}/{max_retries})...")
                time.sleep(15)

    if not merged_script:
        print("[AGENT 2] ERROR: No script generated after all attempts.")
        return None

    panels = merged_script.get("panels", [])
    characters = merged_script.get("characters", [])
    hook = merged_script.get("hook", "")
    story_overview = merged_script.get("story_overview", "")
    chapter_summary = merged_script.get("chapter_summary", "")
    next_hook = merged_script.get("next_chapter_hook", "")

    # Build legacy text format
    legacy_lines = []
    if hook:
        legacy_lines.append(f"[HOOK]\n{hook}\n")
    if story_overview:
        legacy_lines.append(f"[STORY SO FAR]\n{story_overview}\n")

    for p in sorted(panels, key=lambda x: x.get("panel_number", 0)):
        pid = p["panel_number"]
        if p.get("skip"):
            legacy_lines.append(f"[PANEL {pid}]\n(Skip: {p.get('skip_reason', 'No reason given')})\n")
            continue
        text = p.get("narration_text", "").strip()
        if text:
            legacy_lines.append(f"[PANEL {pid}]\n{text}\n")

    if next_hook:
        legacy_lines.append(f"[NEXT CHAPTER]\n{next_hook}\n")

    # Write legacy format
    final_text = "\n".join(legacy_lines)
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(final_text)

    # Write structured JSON
    final_json = {
        "hook": hook,
        "hook_style": merged_script.get("hook_style", ""),
        "story_overview": story_overview,
        "chapter_summary": chapter_summary,
        "next_chapter_hook": next_hook,
        "panels": sorted(panels, key=lambda x: x.get("panel_number", 0)),
        "characters": characters,
    }
    with open(json_output, "w", encoding="utf-8") as f:
        json.dump(final_json, f, indent=2, ensure_ascii=False)

    # Update panel_metadata.json with skip info
    try:
        if os.path.exists(metadata_path):
            with open(metadata_path, "r", encoding="utf-8") as f:
                metadata = json.load(f)
            panel_map = {p["panel_number"]: p for p in panels}
            for meta in metadata:
                pid = int(meta.get("id", meta.get("panel_number", 0)))
                if pid in panel_map:
                    meta["included"] = not panel_map[pid].get("skip", False)
                    meta["skip_reason"] = panel_map[pid].get("skip_reason", "")
                    meta["tone"] = panel_map[pid].get("tone", "neutral")
                    meta["characters_present"] = panel_map[pid].get("characters_present", [])
                    meta["cliffhanger"] = panel_map[pid].get("cliffhanger", False)
            with open(metadata_path, "w", encoding="utf-8") as f:
                json.dump(metadata, f, indent=2)
            print(f"[AGENT 2] Updated metadata ({len(metadata)} panels)")
    except Exception as e:
        print(f"[AGENT 2] Warning: metadata update failed: {e}")

    # Update character memory
    try:
        if characters:
            for c in characters:
                name = c.get("name")
                if not name:
                    continue
                if name not in project_mem.setdefault("characters", {}):
                    project_mem["characters"][name] = {"first_seen_chapter": ch_num}
                if c.get("designation"):
                    project_mem["characters"][name]["designation"] = c["designation"]
                if c.get("role"):
                    project_mem["characters"][name]["role"] = c["role"]
                if c.get("personality"):
                    project_mem["characters"][name]["personality"] = c["personality"]
                project_mem["characters"][name]["last_seen_chapter"] = ch_num
        memory.save_memory(project_mem)
    except Exception as e:
        print(f"[AGENT 2] Warning: failed to save characters to memory: {e}")

    # Save chapter summary to memory
    try:
        summary_text = chapter_summary or (panels[-1]["narration_text"][:200] if panels else "")
        last_text = panels[-1]["narration_text"] if panels else ""
        cliff_text = next_hook or (panels[-1].get("narration_text", "") if panels else "")
        memory.record_chapter(project_mem, ch_num, summary_text, last_text, cliff_text)
    except Exception as e:
        print(f"[AGENT 2] Warning: failed to save chapter summary: {e}")

    # Stats
    included = [p for p in panels if not p.get("skip")]
    skipped = [p for p in panels if p.get("skip")]
    total_words = sum(len(p.get("narration_text", "").split()) for p in included)
    chars_used = set()
    for p in included:
        chars_used.update(p.get("characters_present", []))
    print(f"[AGENT 2] Script generated: {len(included)} included, {len(skipped)} skipped, {total_words} words, {len(chars_used)} unique characters")
    print(f"[AGENT 2] -> {output_file} (legacy text)")
    print(f"[AGENT 2] -> {json_output} (structured JSON)")
    return output_file


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate manhwa script using NIM function calling")
    parser.add_argument("--ocr", default=None)
    parser.add_argument("--output", default=None)
    parser.add_argument("--project", default="default")
    parser.add_argument("--chapters", default="all")
    parser.add_argument("--from-chapter", type=int, default=1)
    parser.add_argument("--style", default="narrative")
    parser.add_argument("--hook", default="auto")
    args = parser.parse_args()
    run(ocr_file=args.ocr, output_file=args.output, project=args.project,
        chapters=args.chapters, from_chapter=args.from_chapter, style=args.style, hook=args.hook)
