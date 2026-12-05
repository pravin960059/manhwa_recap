"""
Thinking Agent — analyzes OCR+VLM data between extraction and scriptwriting.
Resolves character identities, groups panels into scenes, corrects OCR errors,
and produces a structured chapter_analysis.json for the scriptwriter.
"""
import os
import sys
import json
import re
import time
from openai import OpenAI
from agents.common import load_config, get_api_key, check_nim_health, get_logger, call_nim_llm, call_nim_vlm
import agents.memory as memory

# Model router integration
try:
    from observability.model_router import get_router, route_and_generate, ModelTier
    MODEL_ROUTER_AVAILABLE = True
except ImportError:
    MODEL_ROUTER_AVAILABLE = False
    get_router = None
    route_and_generate = None
    ModelTier = None

# Vector memory integration
try:
    from agents.memory_vector import get_vector_memory, update_vector_memory_incremental
    VECTOR_MEMORY_AVAILABLE = True
except ImportError:
    VECTOR_MEMORY_AVAILABLE = False
    get_vector_memory = None
    update_vector_memory_incremental = None

log = get_logger("thinker")

THINK_SYSTEM_PROMPT = """You are an elite Manhwa Recap Chapter Analysis Agent. Your role is to analyze raw panel extraction data and output a structured, production-ready scene & character analysis JSON.

SITUATION & CONTEXT:
You process raw OCR dialogue, VLM visual descriptions, and character guesses alongside an authoritative Story Bible, Character Memory Graph, and Vector Memory context.

TASK & INSTRUCTIONS:
1. RESOLVE CHARACTER IDENTITIES: Map generic VLM labels (e.g., "blonde boy", "muscular knight") to canonical names from <story_bible> and <character_graph>.
2. GROUP INTO SCENES: Cluster consecutive panels into distinct narrative scenes by location, present characters, and plot beats.
3. CORRECT OCR ERRORS: Fix Korean onomatopoeia/SFX artifacts and typos.
4. IDENTIFY PLOT DEVELOPMENTS: Extract major plot developments and ongoing character arc updates.

CHAIN-OF-THOUGHT REASONING (CoT):
Analyze the panel sequence step-by-step:
- Step 1: Identify character appearances per panel and cross-reference with <story_bible>.
- Step 2: Detect location/scene changes and mark scene bounds.
- Step 3: Summarize plot developments and character actions.

CONSTRAINTS & OUTPUT TEMPLATE:
- Temperature target: Low (0.15) for maximum factual accuracy and zero hallucination.
- Output ONLY valid JSON matching the exact schema below.
- Do NOT include markdown code blocks, backticks, conversational intro, or trailing notes.
- Your output MUST start with `{` and end with `}`.

Exact Output Schema:
{
  "scene_breakdown": [
    {
      "location": "Location Name",
      "mood": "action/suspense/emotional/neutral",
      "action_summary": "Detailed summary of scene action",
      "panels": [1, 2, 3],
      "characters_present": ["Canonical Name 1", "Canonical Name 2"]
    }
  ],
  "character_identities": [
    {
      "panel_id": 1,
      "original_vlm_label": "original guess",
      "resolved_name": "Canonical Name",
      "confidence": "high/medium/low"
    }
  ],
  "plot_developments": ["Development 1", "Development 2"],
  "character_arcs": {
    "Canonical Name": "Summary of character actions and development in this chapter"
  }
}
"""

def _build_panel_summary(ocr_data, max_panels=80):
    """Build a compact representation of panel data for the LLM."""
    lines = []
    panels = ocr_data if isinstance(ocr_data, list) else [ocr_data[k] for k in sorted(ocr_data.keys(), key=int)]

    for p in panels[:max_panels]:
        pid = p.get("panel_id", "?")
        parts = [f"P{pid}"]
        if p.get("dialogue"):
            parts.append(f'text:"{p["dialogue"][:120]}"')
        if p.get("sfx"):
            parts.append(f'sfx:"{p["sfx"]}"')
        if p.get("visual_description"):
            parts.append(f'vis:"{p["visual_description"][:100]}"')
        chars = p.get("characters_visible", [])
        if chars:
            parts.append(f'chars:[{",".join(chars[:3])}]')
        emo = p.get("emotion_type", "")
        if emo and emo != "neutral":
            parts.append(f'emo:{emo}')
        if p.get("is_key_moment"):
            parts.append("KEY")
        lines.append(" | ".join(parts))

    if len(panels) > max_panels:
        lines.append(f"... ({len(panels) - max_panels} more panels omitted)")

    return "\n".join(lines)


def _apply_resolved_identities(ocr_data, resolved_identities):
    """Apply resolved character identities to OCR data, replacing generic labels with actual names."""
    if not resolved_identities:
        return ocr_data
    
    # Build a mapping from (generic_label, panel_id) -> resolved_name
    identity_map = {}
    for key, resolved in resolved_identities.items():
        # Parse key like "muscular man (panel 10)" or "Man (panel 5)"
        match = re.match(r'^(.+?)\s*\(panel\s+(\d+)\)$', key.strip(), re.IGNORECASE)
        if match:
            generic_label = match.group(1).strip().lower()
            panel_id = int(match.group(2))
            # Skip if resolved is a "new:" description
            if not resolved.lower().startswith("new:"):
                identity_map[(generic_label, panel_id)] = resolved
    
    # Apply to OCR data
    enhanced_data = []
    for panel in ocr_data:
        panel_copy = panel.copy()
        panel_id = panel.get("panel_id", 0)
        chars_visible = panel.get("characters_visible", [])
        new_chars = []
        for char in chars_visible:
            char_lower = char.strip().lower()
            # Check if this character label in this panel has a resolution
            if (char_lower, panel_id) in identity_map:
                resolved = identity_map[(char_lower, panel_id)]
                new_chars.append(resolved)
            else:
                new_chars.append(char)
        panel_copy["characters_visible"] = new_chars
        enhanced_data.append(panel_copy)
    
    return enhanced_data


def _save_enhanced_ocr(ocr_data, series_name, chapter_num, output_dir):
    """Save enhanced OCR data with resolved identities applied."""
    os.makedirs(output_dir, exist_ok=True)
    output_file = os.path.join(output_dir, "ocr_enhanced.json")
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(ocr_data, f, indent=2, ensure_ascii=False)
    log.info(f"Enhanced OCR saved to {output_file}")
    return output_file


def analyze_chapter(ocr_file, series_name, chapter_num, output_file):
    config = load_config()

    with open(ocr_file, "r", encoding="utf-8") as f:
        ocr_raw = json.load(f)

    if isinstance(ocr_raw, list):
        ocr_data = ocr_raw
    else:
        ocr_data = [ocr_raw[k] for k in sorted(ocr_raw.keys(), key=int)]

    # Build memory context
    mem_context = memory.compact_graph_context(series_name, max_chars=3000)
    chapter_ctx = memory.get_context_for_chapter(series_name, chapter_num)

    # Add vector memory context (semantic search for relevant info)
    vector_context = ""
    if VECTOR_MEMORY_AVAILABLE and get_vector_memory is not None:
        try:
            vm = get_vector_memory(series_name)
            if vm and vm.model is not None:
                # Search for relevant characters and plot points
                char_results = vm.search_characters(f"chapter {chapter_num} main characters", top_k=5)
                plot_results = vm.search_plot(f"chapter {chapter_num} plot developments", top_k=5)
                
                if char_results or plot_results:
                    vector_context = "--- VECTOR MEMORY (semantic search) ---\n"
                    if char_results:
                        vector_context += "Relevant Characters:\n"
                        for cr in char_results:
                            vector_context += f"  - {cr['name']} (role: {cr.get('role')}, appearances: {cr.get('appearances')}, score: {cr.get('similarity_score', 0):.3f})\n"
                    if plot_results:
                        vector_context += "Relevant Plot Points:\n"
                        for pr in plot_results:
                            if pr.get("type") == "plot_thread":
                                vector_context += f"  - Plot Thread: {pr.get('description')} (status: {pr.get('status')}, score: {pr.get('similarity_score', 0):.3f})\n"
                            else:
                                vector_context += f"  - Chapter {pr.get('chapter')} Ending: {pr.get('content')[:100]}... (score: {pr.get('similarity_score', 0):.3f})\n"
        except Exception as e:
            log.warning(f"Vector memory query failed: {e}")

    panel_summary = _build_panel_summary(ocr_data)
    panel_count = len(ocr_data)

    user_prompt = f"""Series: {series_name}
Chapter: {chapter_num}
Total panels: {panel_count}

--- KNOWN CHARACTERS & RELATIONSHIPS ---
{mem_context if mem_context else "(First chapter — no prior characters)"}

{vector_context if vector_context else ""}--- PREVIOUS CHAPTER ENDING ---
{chapter_ctx.get('last_cliffhanger', 'None (start of series)')}

--- PANEL DATA ---
{panel_summary}

Analyze this chapter. Resolve character identities, group into scenes, and correct any OCR errors. Output ONLY valid JSON."""

    api_key = get_api_key(config)
    base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
    model = config.get("nim_llm_model", "meta/llama-3.1-70b-instruct")
    nim_client = OpenAI(base_url=base_url, api_key=api_key) if api_key else None

    if not check_nim_health(config) and not MODEL_ROUTER_AVAILABLE and not nim_client:
        log.warning("NIM not available and model router not available — generating basic analysis locally")
        result = _local_fallback_analysis(ocr_data, series_name, chapter_num)
        _save_analysis(result, output_file)
        return result

    # Initialize model router for SLM/LLM cascading
    router = None
    if MODEL_ROUTER_AVAILABLE:
        try:
            router = get_router()
            log.info("Model router initialized for SLM/LLM cascading")
        except Exception as e:
            log.warning(f"Model router initialization failed: {e}")

    use_router = MODEL_ROUTER_AVAILABLE

    for attempt in range(3):
        try:
            current_model = model if attempt < 2 else config.get("nim_llm_fallback", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning")
            log.info(f"Thinking agent attempt {attempt+1} using {current_model}...")
            content = None

            # Use model router if available
            if use_router and router:
                decision = router.route(
                    task_description="Analyze manhwa chapter with character identification, scene grouping, and OCR corrections",
                    context={"panels": panel_count, "task_type": "chapter_analysis"},
                    require_capabilities=["analysis", "reasoning", "character-identification", "scene-grouping"],
                    preferred_tier=ModelTier.SLM
                )
                
                # Attempt local SLM if recommended
                if decision.tier == ModelTier.SLM and decision.selected_model in router.clients:
                    try:
                        log.info(f"Router selected local SLM: {decision.selected_model} ({decision.reasoning})")
                        content = router.clients[decision.selected_model].generate(
                            system_prompt=THINK_SYSTEM_PROMPT,
                            user_prompt=user_prompt,
                            max_tokens=4096,
                            temperature=0.2
                        )
                    except Exception as slm_err:
                        log.warning(f"Local SLM {decision.selected_model} failed: {slm_err}. Falling back to NIM LLM with RAG.")
                        content = None

                # Fallback to NIM LLM if local SLM failed or LLM selected
                if not content and nim_client:
                    log.info(f"Routing to NIM LLM: {current_model}")
                    response = call_nim_llm(
                        nim_client, current_model,
                        [{"role": "system", "content": THINK_SYSTEM_PROMPT},
                         {"role": "user", "content": user_prompt}],
                        max_tokens=4096, temperature=0.2, timeout=120.0
                    )
                    content = response.choices[0].message.content.strip()
            elif nim_client:
                # Use NIM directly
                response = call_nim_llm(
                    nim_client, current_model,
                    [{"role": "system", "content": THINK_SYSTEM_PROMPT},
                     {"role": "user", "content": user_prompt}],
                    max_tokens=4096, temperature=0.2, timeout=120.0,
                    response_format={"type": "json_object"}
                )
                content = response.choices[0].message.content.strip()
            
            if not content:
                log.warning(f"Attempt {attempt+1} produced no content.")
                continue
            
            # Basic cleanup if markdown backticks were used
            if content.startswith("```json"):
                content = content[7:]
            if content.startswith("```"):
                content = content[3:]
            if content.endswith("```"):
                content = content[:-3]
            content = content.strip()
            
            result = json.loads(content)
            
            # Validate basic structure
            if "scene_breakdown" not in result:
                log.warning("JSON missing scene_breakdown")
                continue
                
            # If everything is good, break the retry loop
            log.info("Analysis completed successfully")
            break
            
        except Exception as e:
            log.warning(f"Attempt {attempt+1} failed: {e}")
            time.sleep(5)
    else:
        # If loop finishes without breaking, all attempts failed
        log.error("All analysis attempts failed. Generating basic fallback analysis.")
        result = _local_fallback_analysis(ocr_data, series_name, chapter_num)

    # Save outputs
    _save_analysis(result, output_file)
    
    # Save enhanced OCR with resolved identities
    output_dir = os.path.dirname(output_file)
    if "resolved_identities" in result:
        enhanced_data = _apply_resolved_identities(ocr_data, result["resolved_identities"])
        _save_enhanced_ocr(enhanced_data, series_name, chapter_num, output_dir)
        
        # Incrementally update vector memory with new characters/plot
        if VECTOR_MEMORY_AVAILABLE and update_vector_memory_incremental is not None:
            log.info("Updating vector memory with new discoveries")
            update_vector_memory_incremental(series_name, chapter_num, result)
            
    return result


def _local_fallback_analysis(ocr_data, series_name, chapter_num):
    """Generate a structural fallback when all LLM calls fail."""
    scenes = []
    current_scene_panels = []
    scene_id = 1

    for panel in ocr_data:
        current_scene_panels.append(panel.get("panel_id", 0))
        if len(current_scene_panels) >= 10:
            scenes.append({
                "scene_id": scene_id,
                "panels": current_scene_panels,
                "location": "Unknown",
                "characters_present": [],
                "action": f"Panels {current_scene_panels[0]}-{current_scene_panels[-1]}",
                "mood": "neutral"
            })
            current_scene_panels = []
            scene_id += 1

    if current_scene_panels:
        scenes.append({
            "scene_id": scene_id,
            "panels": current_scene_panels,
            "location": "Unknown",
            "characters_present": [],
            "action": f"Panels {current_scene_panels[0]}-{current_scene_panels[-1]}",
            "mood": "neutral"
        })

    char_appearances = {}
    for panel in ocr_data:
        for char in panel.get("characters_visible", []):
            valid = memory.validate_character_name(char)
            if valid:
                if valid not in char_appearances:
                    char_appearances[valid] = {"panels": [], "role": "supporting", "arc_this_chapter": ""}
                char_appearances[valid]["panels"].append(panel.get("panel_id", 0))

    return {
        "chapter_summary": f"Chapter {chapter_num} of {series_name}",
        "scene_breakdown": scenes,
        "character_appearances": char_appearances,
        "resolved_identities": {},
        "new_characters": {},
        "plot_developments": [],
        "dialogue_corrections": {}
    }

def _save_analysis(result, output_file):
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    log.info(f"Analysis saved to {output_file}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Thinking Agent — parses panel extraction data and yields chapter analysis JSON")
    parser.add_argument("--ocr", required=True, help="Path to raw OCR/VLM json file")
    parser.add_argument("--series", required=True, help="Series name")
    parser.add_argument("--chapter", type=int, required=True, help="Chapter number")
    parser.add_argument("--output", required=True, help="Path to save output chapter_analysis.json")
    args = parser.parse_args()
    
    analyze_chapter(
        ocr_file=args.ocr,
        series_name=args.series,
        chapter_num=args.chapter,
        output_file=args.output
    )
