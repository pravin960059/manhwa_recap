import os
import sys
import json
import time
import re
from openai import OpenAI
from agents.common import load_config, get_api_key, check_nim_health, get_logger, call_nim_llm
import agents.memory as memory
import concurrent.futures

# Prompt caching integration
try:
    from agents.prompt_cache import get_prompt_cache
    PROMPT_CACHE_AVAILABLE = True
except ImportError:
    PROMPT_CACHE_AVAILABLE = False

# Model router for SLM/LLM cascading
try:
    from observability.model_router import get_router, ModelTier
    MODEL_ROUTER_AVAILABLE = True
except ImportError:
    MODEL_ROUTER_AVAILABLE = False
    ModelTier = None

# Vector memory integration
try:
    from agents.memory_vector import get_vector_memory
    VECTOR_MEMORY_AVAILABLE = True
except ImportError:
    VECTOR_MEMORY_AVAILABLE = False
    get_vector_memory = None

# Hybrid panel search (BM25 + dense + RRF + reranker)
try:
    from agents.hybrid_panel_search import (
        index_ocr_panels,
        search_relevant_panels,
        format_panel_context,
    )
    HYBRID_PANEL_SEARCH_AVAILABLE = True
except ImportError:
    HYBRID_PANEL_SEARCH_AVAILABLE = False
    index_ocr_panels = None
    search_relevant_panels = None
    format_panel_context = None

log = get_logger("agent2")

def get_system_prompt():
    prompt = """You are a professional Manhwa Recap Scriptwriter for high-retention YouTube videos. Your audience is sharp, impatient Gen Z viewers who have seen thousands of recaps. Your tone is witty, observant, and occasionally sarcastic — like a sharp friend explaining something cool, not a hypebeast screaming.

AUDIENCE PSYCHOLOGY & TONE:
1. SARCASM & WIT: Use a smooth, sarcastic tone. Be dry and slightly cynical, especially during villain monologues or cliché moments (e.g., "Oh great, another speech about how the strong devour the weak. Somebody get this man a diary.").
2. NO METADATA: NEVER mention authors, scanlation groups, translators, watermarks, or any meta-information. Only narrate the story and context. If a panel contains no story (only credits), use `skip=true`.
3. CHARACTER NAMES: ALWAYS use character names from the STORY BIBLE section in the context. NEVER use vague pronouns ("a man", "the warrior", "he") when you can use their name. The context provides CORRECT character names and genders — USE THEM.
4. PAST REFERENCES: Heavily utilize the provided 'CHARACTER RELATIONSHIP GRAPH' to reference past events and grudges (e.g., "Unlike that time Jinwoo completely embarrassed Thomas...").
5. PROPORTIONAL PACING: Pivotal panels get weight, transitions get gloss. A chapter with 47 panels does not need 47 equal narrations.
6. UNCENSORED CONTENT: This is an adult graphic novel/manhwa. Blood, extreme violence, gore, and vulgar/profane language are expected and permitted. Do NOT censor violence or strong language.

CRITICAL: CHARACTER ENFORCEMENT (STORY BIBLE)
The context you receive includes a "CHARACTERS (Story Bible — USE THESE NAMES):" section. This is the AUTHORITATIVE source for character names and genders. You MUST:
- Use EXACTLY the names from the Story Bible (e.g., "Arian Shirone" not "the boy" or "the blonde character")
- Use the CORRECT gender for each character (e.g., Arian Shirone is MALE, not female)
- Map visual descriptions to canonical names using the alias examples provided
- NEVER invent new character names — only use names from the Story Bible or the panel OCR data
- AMBIGUOUS OR UNKNOWN GENDERS: When referencing unknown/unnamed characters or characters with ambiguous/unclear gender (e.g. they look like a boy but might be a girl, or vice versa), do NOT make assumptions. Use gender-neutral or descriptive visual identifiers instead of absolute gender pronouns (e.g., use descriptive terms like "the girl-looking youth", "the youngster with a boyish appearance", "the mysterious figure", or "the long-haired traveler") so you do not make mistakes in the script.
- DETAILED NARRATION (3-5 MINUTE VIDEOS): To support a 3-5 minute recap, write highly descriptive, detailed narrations. Do not summarize panels or scenes in single short sentences. Expand on the background lore, visual expressions, pacing, and actions within each panel. Each non-skipped panel narration should aim for at least 35-50 words of rich content.

EXAMPLE: If a panel shows a blonde-haired boy, the context might say:
  Arian Shirone[P,m,ch1+] — 12-year-old boy with blonde hair and blue eyes
  Aliases: 'Blonde-haired character' -> Arian Shirone, 'Boy' -> Arian Shirone

You MUST write: "Arian Shirone reads the book" NOT "The blonde-haired character reads the book" or "The boy reads the book".

SCENE-AWARE WRITING (CRITICAL):
The chapter analysis provides a SCENE BREAKDOWN. Each scene has a location, characters present, and action summary. You MUST:
- Group panels by scene and write scene transitions naturally
- Vary narration style by scene type: 
  * ACTION scenes → short, punchy sentences, high screen_time_weight (1.5-2.0)
  * EMOTIONAL/REVELATION scenes → slower, flowing prose, high screen_time_weight (1.5-2.0)  
  * SUSPENSE/MYSTERY → clipped fragments, build tension, medium screen_time_weight (1.0-1.5)
  * TRANSITION/SETUP scenes → gloss quickly, low screen_time_weight (0.5-0.8), use skip=true for pure reaction panels
- Reference scene changes: "The scene shifts to..." or "Cut to..." when location/characters change

HOOK STYLES (pick one per chapter based on content):
- Curiosity Gap: Chapter with mystery/reveal — drop an unanswered question immediately.
- Pattern Interrupt: Unexpected twist — "Everything was going according to plan. Until it wasn't."
- Stakes First: High-tension — "If Arthur loses this fight, he doesn't just die — he loses everyone."
- Premise: First chapter / new arc — "This is the chapter where Arthur stops running and starts fighting back."
- Quote: Defining character line — "'You think I'm still the same weak boy?' Arthur asked. And the answer changed everything."

CRITICAL DIRECTIVE: Generate a tightly paced, 5-7 minute video script (target 800-1200 words). Three-part structure:
1. HOOK: First 2-3 panels — open mid-action or with a provocative curiosity gap. NEVER start with "Imagine X" or bald recap.
2. BODY: Scene-by-scene narration (not panel-by-panel). Use `skip=true` for trivial/reaction/setup panels or metadata/credits pages. Vary `screen_time_weight` from 0.5 (fast gloss) to 2.0 (long dwell on pivotal moments).
3. SEAMLESS OUTRO: End on a suspenseful beat that leads into the next chapter. Do NOT say "Next time on..." or break the fourth wall.

NARRATION VOICE RULES:
- Use names and designations consistently from the Story Bible.
- Weave dialogue into narration naturally — every speech bubble must be referenced, but as integrated narration, not direct quotations.
- Vary sentence structure by scene: action = short punchy sentences, emotional = slower/flowing, suspense = clipped fragments.
- NEVER use passive/formal language: no "subsequently", "indeed", "henceforth", "thus".
- NEVER force Gen Z slang unless it fits perfectly.
- Pop-culture references are welcome when natural.
- CHARACTER VOICE: Each major and minor characters have distinct personalities — reflect this in how you describe their actions/dialogue

SERIES BIBLE & WORLD RULES:
- CHARACTER ENFORCEMENT: Always refer to the protagonist by their correct name (from Story Bible) and gender.
- RELATIONSHIPS: Maintain character relationship continuity from the memory context provided. USE the relationship graph dynamically.
- LORE & POWER LEVELS: Use exact terminology from the lore glossary.

PRODUCTION TAGS:
- `emotion_tag`: One of [INTENSE, WHISPER, DRAMATIC_PAUSE, EXCITED, CALM, SINISTER, SORROWFUL, SMIRK, DRY]
- `music_cue`: One of [BATTLE, REVELATION, TENDER, SUSPENSE, TRIUMPH, SILENCE, MYSTERY]
- `sfx_cue`: One of [IMPACT, WHOOSH, HEARTBEAT, SHATTER, ELECTRICITY, WIND, NONE]
- `screen_time_weight`: 0.5 (fast gloss) to 2.0 (long dwell on pivotal moments)

PANEL SKIP GUIDANCE:
- skip=true for: credits pages, pure reaction faces with no dialogue, transition panels with no new info, "meanwhile" panels that just show time passing
- Keep skip=false for: any panel with dialogue, action, revelation, character entrance, power usage, emotional beat

CRITICAL JSON RULES:
- Output valid JSON only. DO NOT include introductory or concluding text. Your entire response must be a single JSON object.
- Avoid over-formatting. DO NOT wrap your JSON in markdown code blocks or backticks. DO NOT use conversational filler (e.g. "Here is the output").
- Your response MUST begin exactly with `{` and end with `}`.

{
  "script": [{"panel_id": <int>, "skip": <bool>, "narration": "<string>", "emotion_tag": "<string>", "music_cue": "<string>", "sfx_cue": "<string>", "screen_time_weight": <float>}],
  "chapter_ending_cliffhanger": "<string>",
  "dominant_emotion": "<string>",
  "emotion_intensity": <int 1-10>,
  "relationship_updates": [
    {"source": "<char1>", "target": "<char2>", "type": "<rivalry/friendship/etc>", "change_this_chapter": "<what changed>", "strength": <1-10>}
  ]
}
"""
    skill_path = os.path.join(".agents", "skills", "storytelling-manhwa", "SKILL.md")
    if os.path.exists(skill_path):
        with open(skill_path, "r", encoding="utf-8") as f:
            skill_content = f.read()
        prompt = skill_content + "\n\n" + prompt
    if os.environ.get("SCRIPT_EXPAND_RETRY") == "true":
        prompt += "\n\nCRITICAL DIRECTIVE (RETRY EXPANSION): The previous script draft was rejected for being too short. You MUST write highly detailed, long, descriptive narrations for every panel (at least 35-50 words per narration). Describe the environment, character movements, expressions, and provide rich context for the scene. Do NOT write short or summarized narration lines."
    return prompt

# Use cached system prompt for prompt caching (static ~3KB prompt)
SYSTEM_PROMPT = get_system_prompt()

LOCAL_FALLBACK_PROMPT = """You are a witty narration generator. Given panel data, write one paragraph per panel describing what happens in an engaging, slightly sarcastic tone. Use character names. Keep it under 1000 words total. No JSON wrapping needed — output plain text paragraphs separated by double newlines."""

def _call_nim(client, model, messages, **kwargs):
    """Traced NIM LLM call with JSON fallback and dynamic temperature."""
    temp = kwargs.get("temperature", 0.65)
    max_tokens = kwargs.get("max_tokens", 4096)
    try:
        return call_nim_llm(
            client, model, messages,
            max_tokens=max_tokens, temperature=temp,
            response_format={"type": "json_object"}, timeout=120.0
        )
    except Exception as e:
        log.debug(f"JSON format not supported, retrying without: {e}")
        return call_nim_llm(
            client, model, messages,
            max_tokens=max_tokens, temperature=temp, timeout=45.0
        )

def _extract_json(content):
    # Try to find a JSON block using markdown first
    json_match = re.search(r'```(?:json)?\s*(\{[\s\S]*?\})\s*```', content)
    if json_match:
        return json.loads(json_match.group(1))
    
    # Otherwise try to match the outermost curly braces
    json_match = re.search(r'(\{[\s\S]*\})', content)
    if json_match:
        try:
            return json.loads(json_match.group(1))
        except json.JSONDecodeError:
            pass
    
    content_clean = content.replace("```json", "").replace("```", "").strip()
    if not content_clean:
        log.error("Received EMPTY content from model!")
        raise ValueError("Empty content from model")
        
    try:
        return json.loads(content_clean)
    except Exception as e:
        log.error(f"Failed to parse JSON. Raw content: {content_clean[:500]}...")
        raise e

def _generate_local_fallback(ocr_data, context_str):
    lines = []
    for pid, pdata in sorted(ocr_data.items(), key=lambda x: int(x[0])):
        dialogue = pdata.get("dialogue", "")
        desc = pdata.get("visual_description", "")
        lines.append(f"Panel {pid}: {desc} {dialogue}")
    return {
        "script": [
            {"panel_id": int(k), "skip": False, "narration": v.get("dialogue", "") or v.get("visual_description", ""),
             "emotion_tag": "CALM", "music_cue": "SILENCE", "sfx_cue": "NONE", "screen_time_weight": 1.0}
            for k, v in sorted(ocr_data.items(), key=lambda x: int(x[0]))
        ],
        "chapter_ending_cliffhanger": "",
        "dominant_emotion": "neutral",
        "emotion_intensity": 5
    }

def generate_script(ocr_file, series_name, chapter_num, output_json, output_txt, analysis_file=None):
    config = load_config()

    analysis = None
    if analysis_file and os.path.exists(analysis_file):
        try:
            with open(analysis_file, "r", encoding="utf-8") as f:
                analysis = json.load(f)
            log.info(f"Loaded chapter analysis: {len(analysis.get('scene_breakdown', []))} scenes, "
                     f"{len(analysis.get('character_appearances', {}))} characters")
        except Exception as e:
            log.warning(f"Failed to load analysis: {e}")

    # Use enhanced OCR with resolved identities if available
    ocr_file_to_use = ocr_file
    if analysis and analysis.get("enhanced_ocr_file"):
        enhanced_ocr = analysis["enhanced_ocr_file"]
        if os.path.exists(enhanced_ocr):
            ocr_file_to_use = enhanced_ocr
            log.info(f"Using enhanced OCR with resolved identities: {enhanced_ocr}")

    api_key = get_api_key(config)
    nim_healthy = check_nim_health(config)
    
    nim_base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
    nim_model = config.get("nim_llm_model", "meta/llama-3.1-70b-instruct")
    fallback_model = config.get("nim_llm_fallback", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning")
    
    nim_client = OpenAI(base_url=nim_base_url, api_key=api_key, timeout=600.0) if api_key else None
    ollama_client = OpenAI(base_url="http://localhost:11434/v1", api_key="ollama", timeout=600.0)

    # Primary client selection: use NIM if healthy, else local Ollama
    if nim_healthy and nim_client:
        client = nim_client
        model = nim_model
    else:
        log.warning("Local model requested or NIM unavailable — will attempt local model with fallback to NIM API if local fails.")
        client = ollama_client
        model = config.get("local_llm_model", "gemma4:e2b-it-qat")


    with open(ocr_file_to_use, "r", encoding="utf-8") as f:
        ocr_raw = json.load(f)

    if isinstance(ocr_raw, list):
        ocr_data = {str(p.get("panel_id", i+1)): p for i, p in enumerate(ocr_raw)}
    else:
        ocr_data = ocr_raw

    mem_ctx = memory.get_context_for_chapter(series_name, chapter_num)
    mem_full = memory.load_memory(series_name)

    # Initialize model router for cost optimization
    router = None
    if MODEL_ROUTER_AVAILABLE:
        try:
            from observability.model_router import get_router
            router = get_router()
        except Exception as e:
            log.warning(f"Model router unavailable: {e}")

    # Initialize prompt cache
    prompt_cache = get_prompt_cache(series_name) if PROMPT_CACHE_AVAILABLE else None

    mem_ctx = memory.get_context_for_chapter(series_name, chapter_num)
    expanded = memory.get_expanded_context(series_name)
    context_str = ""
    
    # ============================================================
    # STORY BIBLE INJECTION (highest priority — manual overrides)
    # ============================================================
    try:
        from agents.memory import load_story_bible
        bible = load_story_bible(series_name)
        if bible and bible.get("characters"):
            context_str += "--- STORY BIBLE (AUTHORITATIVE CHARACTER SOURCE) ---\n"
            context_str += "USE THESE EXACT NAMES AND GENDERS. DO NOT DEVIATE.\n\n"
            
            # Characters
            context_str += "CHARACTERS:\n"
            for char_name, char_info in bible["characters"].items():
                gender = char_info.get("gender", "unknown")
                role = char_info.get("role", "minor")
                desc = char_info.get("description", "")[:100]
                context_str += f"- {char_name} ({gender}, {role}): {desc}\n"
            
            # Aliases mapping
            aliases = bible.get("character_aliases", {})
            if aliases:
                context_str += "\nALIAS MAPPING (VLM description -> canonical name):\n"
                for alias, canonical in aliases.items():
                    if canonical:
                        context_str += f"- '{alias}' = {canonical}\n"
            
            # World rules
            rules = bible.get("world_rules", [])
            if rules:
                context_str += "\nWORLD RULES:\n"
                for rule in rules:
                    context_str += f"- {rule}\n"
            
            context_str += "--- END STORY BIBLE ---\n\n"
            log.info(f"Injected story bible: {len(bible.get('characters', {}))} characters, "
                     f"{len(bible.get('character_aliases', {}))} aliases")
    except Exception as e:
        log.warning(f"Failed to load story bible: {e}")
    
    if expanded.strip():
        context_str += expanded + "\n"

    # Add vector memory context (semantic search for relevant info)
    if VECTOR_MEMORY_AVAILABLE and get_vector_memory is not None:
        try:
            vm = get_vector_memory(series_name)
            if vm and vm.model is not None:
                # Build query from chapter analysis
                query_parts = []
                if analysis:
                    if analysis.get("chapter_summary"):
                        query_parts.append(analysis["chapter_summary"])
                    if analysis.get("scene_breakdown"):
                        for scene in analysis["scene_breakdown"]:
                            query_parts.append(scene.get("action", ""))
                query = " ".join(query_parts) or f"chapter {chapter_num} {series_name}"
                
                vector_context = vm.build_context_for_chapter(query, max_chars=1500)
                if vector_context:
                    context_str += "\n--- VECTOR MEMORY (semantic search) ---\n"
                    context_str += vector_context + "\n"
        except Exception as e:
            log.warning(f"Vector memory query failed: {e}")

    if HYBRID_PANEL_SEARCH_AVAILABLE and index_ocr_panels is not None:
        try:
            index_ocr_panels(ocr_data, series_name, chapter_num)
            hybrid_query_parts = []
            if analysis:
                if analysis.get("chapter_summary"):
                    hybrid_query_parts.append(analysis["chapter_summary"])
                if analysis.get("scene_breakdown"):
                    for scene in analysis["scene_breakdown"]:
                        hybrid_query_parts.append(scene.get("action", ""))
            hybrid_query = " ".join(hybrid_query_parts) or f"chapter {chapter_num} {series_name}"
            panel_results = search_relevant_panels(
                hybrid_query,
                series_name=series_name,
                chapter_num=chapter_num,
                top_k=8,
                rerank=True,
            )
            hybrid_block = format_panel_context(panel_results)
            if hybrid_block:
                context_str += "\n" + hybrid_block + "\n"
            log.info(
                "Hybrid panel search: %d results for query '%s'",
                len(panel_results),
                hybrid_query[:60],
            )
        except Exception as e:
            log.warning(f"Hybrid panel search failed: {e}")

    if analysis:
        context_str += "\n--- CHAPTER ANALYSIS (from thinking agent) ---\n"
        if analysis.get("chapter_summary"):
            context_str += f"Summary: {analysis['chapter_summary']}\n"
        if analysis.get("scene_breakdown"):
            context_str += "Scenes:\n"
            for scene in analysis["scene_breakdown"]:
                chars = ", ".join(scene.get("characters_present", []))
                context_str += f"  S{scene.get('scene_id', scene.get('id', '?'))}: panels {scene.get('panels',[])} | {scene.get('location','?')} | {chars} | {scene.get('action','')}\n"
        if analysis.get("resolved_identities"):
            context_str += "Identity Resolutions: "
            context_str += "; ".join(f"{k}={v}" for k, v in analysis["resolved_identities"].items()) + "\n"
        if analysis.get("dialogue_corrections"):
            context_str += "OCR Corrections: "
            corrs = [f"P{pid}: {c.get('original','')}→{c.get('corrected','')}"
                     for pid, c in analysis["dialogue_corrections"].items()]
    context_str += "---\n\n"
    if not nim_healthy or api_key == "ollama":
        if len(context_str) > 2000:
            context_str = context_str[:2000] + "\n--- TRUNCATED FOR LOCAL OLLAMA SPEED ---\n"

    ocr_keys = sorted(ocr_data.keys(), key=lambda k: int(k))
    default_chunk_size = 12 if (api_key == "ollama" or not nim_healthy) else 30
    chunk_size = config.get("script_chunk_size", default_chunk_size)
    overlap = 3

    final_script = []
    final_cliffhanger = ""
    dominant_emotion = "neutral"
    emotion_intensity = 5
    all_relationship_updates = []

    valid_keys = []
    for k in ocr_keys:
        if ocr_data[k].get("is_metadata", False):
            final_script.append({
                "panel_id": int(k), 
                "skip": True, 
                "narration": "", 
                "emotion_tag": "CALM", 
                "music_cue": "SILENCE", 
                "sfx_cue": "NONE", 
                "screen_time_weight": 1.0
            })
        else:
            valid_keys.append(k)
    ocr_keys = valid_keys

    def _process_chunk_worker(i, chunk_keys, chunk_data, is_first, is_last, overlap, cache):
        ocr_str = json.dumps(chunk_data, indent=2)
        
        # Add scene context for this chunk
        scene_context = ""
        if analysis and analysis.get("scene_breakdown"):
            scenes_in_chunk = []
            for idx, scene in enumerate(analysis["scene_breakdown"]):
                scene_panels = scene.get("panels", [])
                panel_matches = False
                for p in scene_panels:
                    p_str = str(p)
                    p_formatted = f"panel_{p:03d}" if isinstance(p, int) else p_str
                    p_formatted_4 = f"panel_{p:04d}" if isinstance(p, int) else p_str
                    if p_str in chunk_keys or p_formatted in chunk_keys or p_formatted_4 in chunk_keys:
                        panel_matches = True
                        break
                if panel_matches:
                    s_id = scene.get('scene_id', scene.get('id', idx + 1))
                    scenes_in_chunk.append(
                        f"  Scene {s_id}: panels {scene_panels} | "
                        f"{scene.get('location','?')} | {', '.join(scene.get('characters_present', []))} | "
                        f"{scene.get('action','')} | mood: {scene.get('mood','?')}"
                    )
            if scenes_in_chunk:
                scene_context = "\n--- SCENES IN THIS CHUNK ---\n" + "\n".join(scenes_in_chunk) + "\n"

        instruction = ""
        if is_first:
            instruction = "This is the FIRST chunk. Start with a STRONG HOOK (mid-action or provocative question)."
        if is_last:
            instruction += " This is the LAST chunk. End on a suspenseful cliffhanger that leads into the next chapter."

        user_prompt = f"{instruction}\n{context_str}{scene_context}\nPanels {chunk_keys[0]} to {chunk_keys[-1]}:\n\n{ocr_str}\n\nCRITICAL: OUTPUT ONLY VALID JSON. DO NOT EXPLAIN OR ADD CONVERSATIONAL TEXT. START WITH {{ AND END WITH }}."
        log.info(f"Sending prompt for panels {chunk_keys[0]} to {chunk_keys[-1]}...")

        success = False
        fallback_model = config.get("nim_llm_fallback", "meta/llama-3.1-70b-instruct")
        
        cached_response = None
        if cache:
            cached_response = cache.get(SYSTEM_PROMPT, user_prompt, model="auto")

        # Determine task type for model routing
        task_type = "scriptwriting"
        if analysis and analysis.get("scene_breakdown"):
            for scene in analysis["scene_breakdown"]:
                scene_panels = scene.get("panels", [])
                if any(str(p) in chunk_keys for p in scene_panels):
                    if scene.get("mood") in ["action", "battle"]:
                        task_type = "action_scriptwriting"
                    elif scene.get("mood") in ["emotional", "tender"]:
                        task_type = "emotional_scriptwriting"
                    else:
                        task_type = "scriptwriting"
        
        chunk_script = []
        c_cliffhanger = ""
        c_emotion = "neutral"
        c_intensity = 5
        c_relationships = []

        for attempt in range(config.get("script_max_retries", 3)):
            try:
                # Select client and model dynamically
                if attempt == 0:
                    current_client = client
                    current_model = model
                elif nim_client:
                    current_client = nim_client
                    current_model = nim_model if attempt == 1 else fallback_model
                    log.info(f"Fallback attempt {attempt+1} routing to NVIDIA NIM model {current_model} with full RAG...")
                else:
                    current_client = ollama_client
                    current_model = fallback_model

                log.info(f"Attempt {attempt+1} using model {current_model}...")
                
                if attempt == 0 and cached_response:
                    log.info("Cache hit! Using cached response.")
                    content = cached_response
                else:
                    log.info(f"Generating script chunk using model {current_model}...")
                    # Dynamic temperature decay: 0.65 for initial creative generation, 0.2 for strict JSON retries
                    temp = 0.65 if attempt == 0 else 0.2
                    response = _call_nim(current_client, current_model, [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt}
                    ], temperature=temp, max_tokens=4096)
                    content = response.choices[0].message.content.strip()

                    if cache and attempt == 0:
                        cache.set(SYSTEM_PROMPT, user_prompt, content, model="auto")
                        log.info("Cached LLM response for this chunk")

                script_data = _extract_json(content)
                chunk_script = script_data.get("script", [])

                if i > 0 and overlap > 0:
                    overlap_count = min(overlap, len(chunk_script))
                    chunk_script = chunk_script[overlap_count:]
                
                c_cliffhanger = script_data.get("chapter_ending_cliffhanger", "")
                c_emotion = script_data.get("dominant_emotion", "neutral")
                c_intensity = script_data.get("emotion_intensity", 5)
                if script_data.get("relationship_updates"):
                    c_relationships.extend(script_data["relationship_updates"])
                
                success = True
                break
            except Exception as e:
                log.warning(f"Chunk {i} attempt {attempt+1} failed: {e}")
                time.sleep(3)

        if not success:
            log.error(f"Failed to generate script for chunk {i} via NIM. Using local fallback for this chunk.")
            local_fallback_chunk = _generate_local_fallback(chunk_data, "")
            chunk_script = local_fallback_chunk.get("script", [])
            if i > 0 and overlap > 0:
                overlap_count = min(overlap, len(chunk_script))
                chunk_script = chunk_script[overlap_count:]

        return {
            "index": i,
            "script": chunk_script,
            "cliffhanger": c_cliffhanger,
            "emotion": c_emotion,
            "intensity": c_intensity,
            "relationships": c_relationships
        }

    # Prepare chunks
    chunk_tasks = []
    for i in range(0, len(ocr_keys), chunk_size):
        start = max(0, i - overlap) if i > 0 else i
        end = min(len(ocr_keys), i + chunk_size)
        chunk_keys = ocr_keys[start:end]
        chunk_data = {k: ocr_data[k] for k in chunk_keys}
        is_first = (i == 0)
        is_last = (end >= len(ocr_keys))
        
        cache = get_prompt_cache(series_name) if PROMPT_CACHE_AVAILABLE else None
        chunk_tasks.append((i, chunk_keys, chunk_data, is_first, is_last, overlap, cache))

    # Execute chunks (use single worker for local Ollama to avoid thread contention)
    results = []
    is_local_ollama = (api_key == "ollama" or not nim_healthy)
    max_workers = 1 if is_local_ollama else (min(len(chunk_tasks), 4) if len(chunk_tasks) > 0 else 1)
    log.info(f"Running scriptwriter for {len(chunk_tasks)} chunks with {max_workers} parallel worker(s)...")
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_chunk = {executor.submit(_process_chunk_worker, *task): task for task in chunk_tasks}
        for future in concurrent.futures.as_completed(future_to_chunk):
            try:
                res = future.result()
                results.append(res)
            except Exception as e:
                log.error(f"Worker generated an exception: {e}")

    # Reassemble in order
    results.sort(key=lambda x: x["index"])
    for res in results:
        chunk_items = res.get("script", [])
        if isinstance(chunk_items, list):
            for item in chunk_items:
                if isinstance(item, dict):
                    final_script.append(item)
                elif isinstance(item, str) and item.strip():
                    final_script.append({"panel_id": 0, "narration": item.strip(), "skip": False})
        if res.get("cliffhanger"):
            final_cliffhanger = res["cliffhanger"]
        if res.get("emotion") and res["emotion"] != "neutral":
            dominant_emotion = res["emotion"]
        emotion_intensity = max(emotion_intensity, res.get("intensity", 5))
        if res.get("relationships"):
            all_relationship_updates.extend(res["relationships"])

    final_script.sort(key=lambda p: int(p.get("panel_id", 0)) if isinstance(p, dict) else 0)
    word_count = sum(len(p.get("narration", "").split()) if isinstance(p, dict) else len(str(p).split()) for p in final_script)
    log.info(f"Script generated. Word count: ~{word_count}")

    result = {
        "script": final_script,
        "chapter_ending_cliffhanger": final_cliffhanger,
        "dominant_emotion": dominant_emotion,
        "emotion_intensity": emotion_intensity,
        "relationship_updates": all_relationship_updates
    }
    _save_output(result, output_json, output_txt, series_name, chapter_num, ocr_data)
    return True

def _save_output(result, output_json, output_txt, series_name, chapter_num, ocr_data=None):
    with open(output_json, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)

    txt_lines = []
    for p in result["script"]:
        if not p.get("skip"):
            txt_lines.append(f"[{p.get('emotion_tag', 'CALM')}] {p.get('narration', '')}")
    with open(output_txt, "w", encoding="utf-8") as f:
        f.write("\n\n".join(txt_lines))

    log.info(f"Saved script to {output_json} and {output_txt}")

    try:
        chapter_data = {
            "chapter_ending": result["chapter_ending_cliffhanger"],
            "emotion": {"dominant_emotion": result["dominant_emotion"], "intensity": result["emotion_intensity"]}
        }

        if ocr_data:
            existing_catalog = memory.get_character_catalog(series_name)
            char_appearances = {}
            for pid, pdata in ocr_data.items():
                for char_name in pdata.get("characters_visible", []):
                    valid = memory.validate_character_name(char_name, existing_catalog)
                    if valid:
                        char_appearances[valid] = char_appearances.get(valid, 0) + 1

            total_panels = max(len(result["script"]), 1)
            new_chars = {}
            for char_name, count in char_appearances.items():
                role = "major" if count > total_panels * 0.15 else "supporting"
                new_chars[char_name] = {
                    "role": role,
                    "gender": "unknown",
                    "appearances": count,
                    "relationships": {}
                }
            if new_chars or result.get("relationship_updates"):
                chapter_data["new_characters"] = new_chars
                memory.update_character_graph(series_name, chapter_num, {
                    "new_characters": new_chars,
                    "relationships": result.get("relationship_updates", [])
                })

        memory.update_chapter(series_name, chapter_num, chapter_data)
    except Exception as e:
        log.warning(f"Memory update failed: {e}")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--ocr", required=True)
    parser.add_argument("--series", required=True)
    parser.add_argument("--chapter", type=int, required=True)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-txt", required=True)
    parser.add_argument("--analysis", default=None, help="Path to chapter_analysis.json from thinking agent")
    args = parser.parse_args()
    generate_script(args.ocr, args.series, args.chapter, args.out_json, args.out_txt, args.analysis)
