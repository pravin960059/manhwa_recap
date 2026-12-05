"""
V2 Project-level persistent memory for character profiles, chapter continuity, and plot state.
"""
import json
import logging
import os
import re
from datetime import datetime
from difflib import SequenceMatcher
from agents.common import load_config

log = logging.getLogger(__name__)

# ============================================================
# Story Bible — Manual character overrides (Phase: Boy→Woman Fix)
# ============================================================

_STORY_BIBLE_CACHE = {}  # series_name -> story_bible dict

def load_story_bible(series_name: str) -> dict:
    """
    Load manually curated story bible for a series.
    
    The story bible contains:
    - Correct character names, genders, roles, aliases
    - Alias mapping (visual descriptions -> canonical names)
    - Gender corrections to override VLM mistakes
    - World rules and plot threads
    
    Returns empty dict if no story bible exists.
    """
    if series_name in _STORY_BIBLE_CACHE:
        return _STORY_BIBLE_CACHE[series_name]
    
    safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(series_name)).strip()
    bible_path = os.path.join("workspace", "projects", safe_name, "story_bible.json")
    
    if not os.path.exists(bible_path):
        log.debug(f"No story bible found at {bible_path}")
        _STORY_BIBLE_CACHE[series_name] = {}
        return {}
    
    try:
        with open(bible_path, "r", encoding="utf-8") as f:
            bible = json.load(f)
        _STORY_BIBLE_CACHE[series_name] = bible
        log.info(f"Loaded story bible for '{series_name}': {len(bible.get('characters', {}))} characters, "
                 f"{len(bible.get('character_aliases', {}))} aliases")
        return bible
    except Exception as e:
        log.warning(f"Failed to load story bible: {e}")
        _STORY_BIBLE_CACHE[series_name] = {}
        return {}


def resolve_alias_in_story_bible(name: str, bible: dict) -> str:
    """
    Resolve a visual description or alias to canonical character name using story bible.
    
    Example: "Blonde-haired character" -> "Arian Shirone"
    
    Returns canonical name if found, otherwise returns original name.
    """
    if not bible or not name:
        return name
    
    aliases = bible.get("character_aliases", {})
    
    # Direct match (case-insensitive)
    name_lower = name.lower().strip()
    for alias, canonical in aliases.items():
        if alias.lower().strip() == name_lower:
            if canonical is None:
                return None  # Garbage entry, should be skipped
            return canonical
    
    # Fuzzy match for close variants
    for alias, canonical in aliases.items():
        if canonical is None:
            continue
        alias_lower = alias.lower().strip()
        ratio = SequenceMatcher(None, name_lower, alias_lower).ratio()
        if ratio > 0.85:
            return canonical
    
    return name


def get_character_from_bible(name: str, bible: dict) -> dict:
    """
    Look up a character in the story bible by name or alias.
    
    Returns:
        dict with gender, role, description if found
        None if not found
    """
    if not bible or not name:
        return None
    
    characters = bible.get("characters", {})
    
    # Direct match
    if name in characters:
        return characters[name]
    
    # Case-insensitive match
    name_lower = name.lower()
    for char_name, char_info in characters.items():
        if char_name.lower() == name_lower:
            return char_info
        # Check aliases
        for alias in char_info.get("aliases", []):
            if alias.lower() == name_lower:
                return char_info
    
    # Try resolving alias first
    canonical = resolve_alias_in_story_bible(name, bible)
    if canonical and canonical in characters:
        return characters[canonical]
    
    return None


GENERIC_LABELS = re.compile(
    r'^(<[^>]+>|man|woman|person|character|human|unknown|unnamed|crowd|group|speaker|reader|'
    r'baby|child|dude|figure|narrator|protagonist|enemy|boss|monster|elder|male|female|'
    r'warrior|knight|mage|rogue|healer|tanker|barbarian|fairy|furry|dwarf|dungeon|bitch|'
    r'horned creature|pixelated character|muscular character|muscular man|'
    r'the man|the narrator|the protagonist|the character|'
    r'old man|older man|young warrior|old warrior|other character|other man|'
    r'hooded figure|night companion|'
    r'group of people|barbarians|punchers|young warriors|'
    r'player|player \d+|man \d+|woman \d+|speaker \d+|'
    r'male character|female character|unnamed character|manhwa character|'
    r'man in .*|man behind .*|character in .*|person with .*|'
    r'white-haired character|purple-haired character|'
    r'gray dragon|red dragon|'
    r'warrior \d+|hand|weapon|user|crowd|the barbarian|brown.haired man|another character|'
    r'young.?man|third man|the crowd|unknown.?man|blonde.?man|white.haired.?swordsman|'
    r'crown|treasure chest|i was slow to catch on|'
    r'^\w{1,2}$)\.?$',
    re.IGNORECASE
)

DESCRIPTION_PATTERN = re.compile(
    r'(\b(man|woman|person|character|figure|creature)\b.+\b(with|in|behind|from)\b'
    r'|^(large|small|tall|short|old|young|muscular|male|female|red-haired|white-haired),?\s)',
    re.IGNORECASE
)

HALLUCINATED_NAMES = {
    'goku', 'eren yeager', 'baki hanma', 'kaneki ken', 'rimuru tempest',
    'touka kirishima', 'armin arlert', 'gowther', 'kongming', 'koichi',
    'kuroko', 'hercules', 'rimurio', 'kurogane', 'ryuu',
    'akira', 'akihito', 'kaito', 'lena', 'sarah', 'john',
    'lila', 'okoro',
}

GARBAGE_PATTERNS = re.compile(
    r'^(tl/n:|qc:|pr:|ts:|rd:|aj:|\?+|survive$|^in$|^step$|^stake$|^zzz$|^serum$|'
    r'starting transmission|the name.s been|hugme|missile|bene[bp]|reget|consol|200year|'
    r'dungeon and stone|hjh|'
    r'warrior \d+|hand$|weapon$|user$|crowd|the barbarian$|brown.haired man$|another character$|'
    r'young.?man$|third man$|the crowd$|unknown.?man$|blonde.?man$|white.haired.?swordsman$|'
    r'crown$|treasure chest$|i was slow to catch on$|'
    r'^\w{1,2}$)',  # Single/double letter names like "W-"
    re.IGNORECASE
)


def validate_character_name(name, existing_catalog=None):
    if not name or not isinstance(name, str):
        return None
    name = name.strip().rstrip('.')
    if len(name) < 2 or len(name) > 40:
        return None
    # Check dedup early so "AYNAR" resolves to existing "Aynar" before rejection
    if existing_catalog:
        canonical = _find_duplicate(name, existing_catalog)
        if canonical:
            return canonical
    if GENERIC_LABELS.match(name):
        return None
    if DESCRIPTION_PATTERN.search(name):
        return None
    if name.lower() in HALLUCINATED_NAMES:
        return None
    if GARBAGE_PATTERNS.match(name):
        return None
    upper_ratio = sum(1 for c in name if c.isupper()) / max(len(name), 1)
    if len(name) > 4 and upper_ratio > 0.8 and ' ' not in name:
        return None
    return name


def _find_duplicate(name, catalog):
    name_lower = name.lower().rstrip('.').strip()
    for existing in catalog:
        existing_lower = existing.lower().rstrip('.').strip()
        if name_lower == existing_lower:
            return existing
        ratio = SequenceMatcher(None, name_lower, existing_lower).ratio()
        if ratio > 0.85 and len(name) > 3:
            return existing
        # "Bjorn Jandel" or "Jandel's Son, Bjorn" should match "Bjorn"
        if existing_lower in name_lower.split() or existing_lower in name_lower.replace("'s ", " ").replace(",", "").split():
            return existing
    return None


# ============================================================
# Character Identity Resolution (Phase 4: Boy→Woman Fix)
# ============================================================

def resolve_character_identity(name: str, vlm_gender: str, vlm_role: str,
                                db_path: str, series_id: int,
                                confidence: float = 1.0,
                                series_name: str = None) -> dict:
    """
    Resolve character identity against story bible + persistent SQLite catalog.
    
    This is the CORE FIX for the "boy→woman" problem:
    1. CHECK STORY BIBLE FIRST — manual overrides for known characters
    2. If character exists in DB, use stored gender/role (ignore VLM guess)
    3. If character is new, use VLM gender but flag if low confidence
    4. If gender conflict detected, use majority vote to override VLM
    
    Args:
        name: Character name from VLM
        vlm_gender: Gender guessed by VLM ("male", "female", "unknown")
        vlm_role: Role guessed by VLM ("protagonist", "antagonist", etc.)
        db_path: Path to SQLite database
        series_id: Series ID in database
        confidence: VLM confidence score (0-1)
        series_name: Series name for story bible lookup (optional)
    
    Returns:
        dict with:
        - name: Canonical character name
        - gender: Resolved gender
        - role: Resolved role
        - source: "story_bible" | "database" | "vlm" | "majority_vote"
        - needs_review: True if gender was overridden or confidence is low
        - conflict_detected: True if VLM and DB disagree
    """
    import sqlite3
    
    result = {
        "name": name,
        "gender": vlm_gender,
        "role": vlm_role,
        "source": "vlm",
        "needs_review": False,
        "conflict_detected": False
    }
    
    # ============================================================
    # STEP 0: CHECK STORY BIBLE FIRST (highest priority override)
    # ============================================================
    if series_name:
        bible = load_story_bible(series_name)
        if bible:
            # Try to resolve alias to canonical name
            canonical = resolve_alias_in_story_bible(name, bible)
            if canonical is None:
                # Story bible says this is garbage — skip it
                log.info(f"Story bible: '{name}' is garbage, skipping")
                result["name"] = None
                result["gender"] = None
                result["role"] = None
                result["source"] = "story_bible"
                return result
            
            if canonical != name:
                log.info(f"Story bible: '{name}' -> '{canonical}'")
                result["name"] = canonical
                name = canonical
            
            # Look up character in story bible
            char_info = get_character_from_bible(name, bible)
            if char_info:
                result["gender"] = char_info.get("gender", vlm_gender)
                result["role"] = char_info.get("role", vlm_role)
                result["source"] = "story_bible"
                log.info(f"Story bible: using gender='{result['gender']}', role='{result['role']}' for '{name}'")
                return result
    
    # ============================================================
    # STEP 1: CHECK DATABASE (existing character)
    # ============================================================
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        
        # Look up existing character in database
        existing = conn.execute("""
            SELECT id, name, gender, role, appearance_count
            FROM characters 
            WHERE series_id = ? AND LOWER(name) = LOWER(?)
        """, (series_id, name)).fetchone()
        
        if existing:
            # Character exists in database
            db_gender = (existing["gender"] or "unknown").lower()
            db_role = (existing["role"] or "minor").lower()
            db_appearances = existing["appearance_count"] or 0
            
            # Check for gender conflict
            if db_gender != "unknown" and vlm_gender != "unknown" and db_gender != vlm_gender:
                # Conflict detected!
                result["conflict_detected"] = True
                
                # Majority vote: if DB has 3+ appearances, override VLM
                if db_appearances >= 3:
                    result["gender"] = db_gender
                    result["role"] = db_role
                    result["source"] = "majority_vote"
                    result["needs_review"] = True
                    
                    log.warning(
                        f"Gender conflict for '{name}': VLM says '{vlm_gender}', "
                        f"DB says '{db_gender}' (based on {db_appearances} appearances). "
                        f"Using DB gender."
                    )
                else:
                    # Low confidence in DB, use VLM but flag for review
                    result["gender"] = vlm_gender
                    result["role"] = vlm_role
                    result["source"] = "vlm"
                    result["needs_review"] = True
                    
                    log.info(
                        f"Gender conflict for '{name}': VLM says '{vlm_gender}', "
                        f"DB says '{db_gender}' (only {db_appearances} appearances). "
                        f"Using VLM but flagging for review."
                    )
            else:
                # No conflict — use database values
                result["gender"] = db_gender if db_gender != "unknown" else vlm_gender
                result["role"] = db_role if db_role != "minor" else vlm_role
                result["source"] = "database"
        
        else:
            # New character — use VLM values
            result["source"] = "vlm"
            
            # Flag for review if low confidence
            if confidence < 0.7:
                result["needs_review"] = True
                log.info(
                    f"New character '{name}' with low confidence ({confidence:.2f}). "
                    f"Flagging for review."
                )
        
        conn.close()
    
    except Exception as e:
        log.warning(f"Failed to resolve character identity: {e}")
        # Fall back to VLM values
        result["source"] = "vlm"
    
    return result


def update_character_in_db(name: str, gender: str, role: str,
                            db_path: str, series_id: int,
                            chapter_num: int, appearance_count: int = 1):
    """
    Update or insert character in SQLite database.
    
    Called after resolve_character_identity() to persist the resolved identity.
    """
    import sqlite3
    
    try:
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA foreign_keys = ON")
        
        # Verify series exists
        series = conn.execute(
            "SELECT id FROM series WHERE id = ?", (series_id,)
        ).fetchone()
        if not series:
            log.warning(f"Series {series_id} not found, cannot update character")
            conn.close()
            return
        
        # Check if character exists
        existing = conn.execute("""
            SELECT id FROM characters 
            WHERE series_id = ? AND LOWER(name) = LOWER(?)
        """, (series_id, name)).fetchone()
        
        if existing:
            # Update existing character
            conn.execute("""
                UPDATE characters 
                SET gender = ?, role = ?,
                    last_appearance_chapter = ?,
                    appearance_count = appearance_count + ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (gender, role, chapter_num, appearance_count, existing["id"]))
        else:
            # Insert new character
            # Generate compact_key
            role_code = (role or "minor")[0].upper()
            gender_code = (gender or "unknown")[0].lower()
            compact_key = f"{name}[{role_code},{gender_code},ch{chapter_num}]"
            
            conn.execute("""
                INSERT INTO characters (series_id, name, gender, role,
                    first_appearance_chapter, last_appearance_chapter,
                    appearance_count, compact_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (series_id, name, gender, role, chapter_num, chapter_num,
                  appearance_count, compact_key))
        
        conn.commit()
        conn.close()
    
    except Exception as e:
        log.warning(f"Failed to update character in DB: {e}")


def prune_low_utility_memories(series_name: str, max_age_chapters: int = 15):
    """
    MIRIX & CoALA Utility Decay Pattern:
    Prunes low-utility, unvalidated transient entries (single appearance, no relationships, >15 chapters old)
    to maintain high memory density and maximum retrieval speed.
    """
    mem = load_memory(series_name)
    catalog = mem.get("character_catalog", {})
    current_chapter = mem.get("total_chapters_processed", 1)
    
    pruned_count = 0
    cleaned_catalog = {}
    
    for name, info in catalog.items():
        appearances = info.get("appearances", 1)
        last_seen = info.get("last_chapter_visible", 1)
        relationships = info.get("relationships", {})
        role = info.get("role", "minor").lower()
        
        # Calculate utility score
        recency = 1.0 if (current_chapter - last_seen) <= 3 else (0.5 ** ((current_chapter - last_seen) / 5))
        freq_score = min(appearances / 5.0, 1.0)
        importance = 1.0 if role in ["protagonist", "antagonist", "major"] else (0.6 if relationships else 0.2)
        
        utility = (0.4 * recency) + (0.3 * freq_score) + (0.3 * importance)
        
        if utility < 0.25 and appearances == 1 and not relationships and (current_chapter - last_seen) > max_age_chapters:
            pruned_count += 1
            log.debug(f"Pruned low-utility memory entry: '{name}' (utility: {utility:.2f})")
            continue
            
        cleaned_catalog[name] = info
        
    mem["character_catalog"] = cleaned_catalog
    save_memory(series_name, mem)
    log.info(f"Memory Pruning ({series_name}): Retained {len(cleaned_catalog)} active nodes, pruned {pruned_count} low-utility entries.")
    return {"retained": len(cleaned_catalog), "pruned": pruned_count}


def cleanup_character_catalog(series_name):
    mem = load_memory(series_name)
    catalog = mem.get("character_catalog", {})
    cleaned = {}
    removed = []
    for name, info in catalog.items():
        valid = validate_character_name(name, cleaned)
        if valid and valid not in cleaned:
            cleaned[valid] = info
        elif valid and valid in cleaned:
            existing = cleaned[valid]
            existing["appearances"] = existing.get("appearances", 0) + info.get("appearances", 0)
            existing["last_chapter_visible"] = max(
                existing.get("last_chapter_visible", 0), info.get("last_chapter_visible", 0)
            )
            for k, v in info.get("relationships", {}).items():
                existing.setdefault("relationships", {})[k] = v
        else:
            removed.append(name)
    mem["character_catalog"] = cleaned
    if "character_graph" in mem:
        graph = mem["character_graph"]
        graph["nodes"] = {k: v for k, v in graph.get("nodes", {}).items() if validate_character_name(k)}
        graph["edges"] = [
            e for e in graph.get("edges", [])
            if validate_character_name(e.get("source")) and validate_character_name(e.get("target"))
        ]
    save_memory(series_name, mem)
    # Automatically run utility decay after catalog cleanup
    prune_low_utility_memories(series_name)
    return {"kept": len(cleaned), "removed": len(removed), "removed_names": removed}


def compact_graph_context(series_name, max_chars=2000):
    mem = load_memory(series_name)
    catalog = mem.get("character_catalog", {})
    graph = mem.get("character_graph", {})

    verified = {}
    for name, info in catalog.items():
        if info.get("appearances", 0) >= 2 or info.get("role") == "major":
            verified[name] = info

    if not verified:
        return ""

    lines = ["[CHARACTERS]"]
    for name, info in sorted(verified.items(), key=lambda x: -x[1].get("appearances", 0)):
        role = info.get("role", "?")[0].upper()
        gender = info.get("gender", "?")[0]
        first = info.get("first_appeared_chapter", "?")
        last = info.get("last_chapter_visible", first)
        ch_range = f"ch{first}" if first == last else f"ch{first}-{last}"
        parts = [f"{name}[{role},{gender},{ch_range}]"]
        rels = info.get("relationships", {})
        if rels:
            rel_strs = [f"{k}:{v}" for k, v in list(rels.items())[:3]]
            parts.append("(" + ",".join(rel_strs) + ")")
        lines.append(" ".join(parts))

    edges = graph.get("edges", [])
    if edges:
        lines.append("[RELATIONS]")
        for e in sorted(edges, key=lambda x: -x.get("strength", 0))[:10]:
            src = e.get("source", "?")
            tgt = e.get("target", "?")
            if src in verified or tgt in verified:
                lines.append(f"{src} --{e.get('type','?')}(str:{e.get('strength',5)})--> {tgt}")

    result = "\n".join(lines)
    if len(result) > max_chars:
        result = result[:max_chars].rsplit("\n", 1)[0]
    return result


def memory_path(series_name: str):
    safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(series_name)).strip()
    path = os.path.join("workspace", "projects", safe_name)
    os.makedirs(path, exist_ok=True)
    return os.path.join(path, "memory.json")


def load_memory(series_name: str):
    path = memory_path(series_name)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "series_title": series_name,
        "total_chapters_processed": 0,
        "character_catalog": {},
        "locations_catalog": {},
        "factions_catalog": {},
        "plot_threads": [],
        "emotion_arc": [],
        "chapter_endings": {},
        "global_synopsis": "",
        "series_arc_position": "beginning",
        "power_levels": {},
        "inventory_catalog": {},
        "lore_glossary": {},
        "objectives": {"short_term": "", "long_term": ""},
        "relationship_dynamics": {},
        "key_mysteries": [],
        "world_rules": [],
        "timeline": "",
        "created_at": datetime.now().isoformat(),
        "updated_at": datetime.now().isoformat()
    }


def save_memory(series_name: str, mem: dict):
    mem["updated_at"] = datetime.now().isoformat()
    path = memory_path(series_name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(mem, f, indent=2)
    try:
        export_memory_html(series_name)
    except Exception as e:
        log.warning(f"Failed auto-exporting memory graph HTML: {e}")


def get_character_catalog(series_name: str) -> dict:
    mem = load_memory(series_name)
    return mem.get("character_catalog", {})


def get_context_for_chapter(series_name: str, chapter_num: int) -> dict:
    mem = load_memory(series_name)
    last_chapter = str(chapter_num - 1)
    return {
        "last_cliffhanger": mem.get("chapter_endings", {}).get(last_chapter, ""),
        "active_plot_threads": get_active_plot_threads(series_name),
        "emotion_arc_trend": get_emotion_arc_trend(series_name),
        "global_synopsis": mem.get("global_synopsis", "")
    }


def get_character_intro_card(series_name: str, name: str) -> dict:
    mem = load_memory(series_name)
    char = mem.get("character_catalog", {}).get(name, {})
    if not char:
        return {}
    display_name = name.upper()
    status = char.get("current_status", "")
    aliases = " | ".join(char.get("aliases", []))
    card_text = status
    if aliases:
        card_text += f" | {aliases}"
    return {
        "display_name": display_name,
        "status": card_text.strip(" |")
    }


def get_active_plot_threads(series_name: str) -> list:
    mem = load_memory(series_name)
    return [t for t in mem.get("plot_threads", []) if t.get("status") in ["active", "unresolved"]]


def get_emotion_arc_trend(series_name: str) -> str:
    mem = load_memory(series_name)
    arc = mem.get("emotion_arc", [])
    if len(arc) < 2:
        return "stable"
    last_two = arc[-2:]
    if last_two[1].get("intensity", 5) > last_two[0].get("intensity", 5):
        return "rising"
    elif last_two[1].get("intensity", 5) < last_two[0].get("intensity", 5):
        return "falling"
    return "stable"


def update_chapter(series_name: str, chapter_number: int, chapter_data: dict):
    mem = load_memory(series_name)
    
    # 1. Update Character Catalog (with validation)
    for name, char_info in chapter_data.get("new_characters", {}).items():
        valid_name = validate_character_name(name, mem["character_catalog"])
        if not valid_name:
            continue

        if valid_name not in mem["character_catalog"]:
            mem["character_catalog"][valid_name] = {
                "first_appeared_chapter": chapter_number,
                "role": char_info.get("role", "Unknown"),
                "gender": char_info.get("gender", "Unknown"),
                "relationships": char_info.get("relationships", {})
            }

        mem["character_catalog"][valid_name].update(char_info)
        if "relationships" in char_info:
            mem["character_catalog"][valid_name]["relationships"] = {
                **mem["character_catalog"][valid_name].get("relationships", {}),
                **char_info["relationships"]
            }

        mem["character_catalog"][valid_name]["last_chapter_visible"] = chapter_number
        
        # Generate compact_key for SQLite
        char = mem["character_catalog"][valid_name]
        role = (char.get("role", "minor") or "minor")[0].upper()
        gender = (char.get("gender", "unknown") or "unknown")[0].lower()
        first = char.get("first_appeared_chapter", chapter_number)
        last = char.get("last_chapter_visible", chapter_number)
        ch_range = f"ch{first}" if first == last else f"ch{first}-{last}"
        char["compact_key"] = f"{valid_name}[{role},{gender},{ch_range}]"
        
    # 2. Update Locations
    for loc_name, loc_info in chapter_data.get("locations", {}).items():
        if loc_name not in mem["locations_catalog"]:
            mem["locations_catalog"][loc_name] = loc_info
            mem["locations_catalog"][loc_name]["introduced_chapter"] = chapter_number
        mem["locations_catalog"][loc_name]["last_visited_chapter"] = chapter_number
        
    # 2b. Update Factions
    if "factions_catalog" not in mem:
        mem["factions_catalog"] = {}
    for faction_name, faction_info in chapter_data.get("factions", {}).items():
        if faction_name not in mem["factions_catalog"]:
            mem["factions_catalog"][faction_name] = faction_info
            mem["factions_catalog"][faction_name]["introduced_chapter"] = chapter_number
        mem["factions_catalog"][faction_name].update(faction_info)
        mem["factions_catalog"][faction_name]["last_referenced_chapter"] = chapter_number
        
    # 3. Update Plot Threads
    for pt in chapter_data.get("plot_threads", []):
        existing = next((t for t in mem["plot_threads"] if t["thread_id"] == pt["thread_id"]), None)
        if existing:
            existing.update(pt)
            existing["last_referenced_chapter"] = chapter_number
        else:
            pt["introduced_chapter"] = chapter_number
            pt["last_referenced_chapter"] = chapter_number
            mem["plot_threads"].append(pt)
            
    # 4. Update Emotion Arc
    if "emotion" in chapter_data:
        mem["emotion_arc"].append({
            "chapter": chapter_number,
            "dominant_emotion": chapter_data["emotion"].get("dominant_emotion", "neutral"),
            "intensity": chapter_data["emotion"].get("intensity", 5)
        })
        
    # 5. Update Endings
    if "chapter_ending" in chapter_data:
        mem["chapter_endings"][str(chapter_number)] = chapter_data["chapter_ending"]
        
    mem["total_chapters_processed"] = max(mem["total_chapters_processed"], chapter_number)
    save_memory(series_name, mem)

def get_expanded_context(series_name: str) -> str:
    mem = load_memory(series_name)
    context_lines = []
    
    # 1. Power Levels
    powers = mem.get("power_levels", {})
    if powers:
        context_lines.append("### POWER LEVELS & ABILITIES:")
        for char, details in powers.items():
            context_lines.append(f"- **{char}**: Stage: {details.get('stage', 'Unknown')} | Skills: {', '.join(details.get('skills', []))}")
            
    # 2. Inventory Catalog
    inventory = mem.get("inventory_catalog", {})
    if inventory:
        context_lines.append("### INVENTORY & ARTIFACTS:")
        for item, details in inventory.items():
            context_lines.append(f"- **{item}** (Owner: {details.get('owner', 'Unknown')}): {details.get('description', '')}")
            
    # 3. Lore Glossary
    lore = mem.get("lore_glossary", {})
    if lore:
        context_lines.append("### LORE GLOSSARY:")
        for term, dfn in lore.items():
            context_lines.append(f"- **{term}**: {dfn}")
            
    # 4. Objectives
    objs = mem.get("objectives", {})
    if objs.get("short_term") or objs.get("long_term"):
        context_lines.append("### CURRENT OBJECTIVES:")
        if objs.get("short_term"):
            context_lines.append(f"- **Short-Term**: {objs.get('short_term')}")
        if objs.get("long_term"):
            context_lines.append(f"- **Long-Term**: {objs.get('long_term')}")
            
    # 5. Relationship Dynamics
    rels = mem.get("relationship_dynamics", {})
    if rels:
        context_lines.append("### RELATIONSHIP DYNAMICS:")
        for pair, status in rels.items():
            context_lines.append(f"- **{pair}**: {status}")
            
    # 6. Key Mysteries
    mysteries = mem.get("key_mysteries", [])
    if mysteries:
        context_lines.append("### KEY MYSTERIES (UNRESOLVED):")
        for m in mysteries:
            context_lines.append(f"- {m}")
            
    # 7. World Rules
    rules = mem.get("world_rules", [])
    if rules:
        context_lines.append("### RULES OF THE WORLD:")
        for r in rules:
            context_lines.append(f"- {r}")
            
    # 8. Timeline
    timeline = mem.get("timeline", "")
    if timeline:
        context_lines.append("### TIMELINE:")
        context_lines.append(f"- {timeline}")
        
    return "\n".join(context_lines)


def init_character_graph():
    return {"nodes": {}, "edges": []}


def get_character_graph(series_name):
    mem = load_memory(series_name)
    if "character_graph" not in mem:
        mem["character_graph"] = init_character_graph()
        save_memory(series_name, mem)
    return mem["character_graph"]


def update_character_graph(series_name, chapter_number, chars_data):
    mem = load_memory(series_name)
    if "character_graph" not in mem:
        mem["character_graph"] = init_character_graph()
    graph = mem["character_graph"]

    for name, char_info in chars_data.get("new_characters", {}).items():
        valid_name = validate_character_name(name, graph.get("nodes", {}))
        if not valid_name:
            continue
        node = graph["nodes"].setdefault(valid_name, {
            "name": valid_name,
            "first_seen": chapter_number,
            "roles": [],
            "aliases": [],
            "gender": "unknown",
            "last_seen": chapter_number,
            "appearance_count": 0,
        })
        node["last_seen"] = chapter_number
        node["appearance_count"] = node.get("appearance_count", 0) + 1
        role = char_info.get("role")
        if role and role not in node.get("roles", []):
            node.setdefault("roles", []).append(role)
        gender = char_info.get("gender")
        if gender and gender != "unknown":
            node["gender"] = gender

    for rel in chars_data.get("relationships", []):
        src = validate_character_name(rel["source"], graph.get("nodes", {}))
        tgt = validate_character_name(rel["target"], graph.get("nodes", {}))
        if not src or not tgt:
            continue
        existing = next(
            (e for e in graph["edges"] if {e["source"], e["target"]} == {src, tgt}),
            None
        )
        if existing:
            existing["last_seen"] = chapter_number
            existing["strength"] = rel.get("strength", existing.get("strength", 5))
            if "history" not in existing:
                existing["history"] = []
            existing["history"].append({
                "chapter": chapter_number,
                "type": rel.get("type"),
                "change": rel.get("change_this_chapter", "unchanged"),
            })
        else:
            graph["edges"].append({
                "source": src,
                "target": tgt,
                "type": rel.get("type", "unknown"),
                "strength": rel.get("strength", 5),
                "first_seen": chapter_number,
                "last_seen": chapter_number,
                "history": [{
                    "chapter": chapter_number,
                    "type": rel.get("type"),
                    "change": rel.get("change_this_chapter", "first_seen"),
                }],
            })

    save_memory(series_name, mem)


def export_memory_html(series_name, output_path=None):
    """Export character memory as an interactive D3.js force-directed graph HTML."""
    mem = load_memory(series_name)
    catalog = mem.get("character_catalog", {})
    graph = mem.get("character_graph", {})

    if not output_path:
        safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(series_name)).strip()
        output_path = os.path.join("workspace", "projects", safe_name, "memory_graph.html")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    nodes_data = []
    node_ids = set()
    for name, info in catalog.items():
        appearances = info.get("appearances", info.get("appearance_count", 1))
        if appearances < 1:
            continue
        role = info.get("role", "unknown").lower()
        node_ids.add(name)
        nodes_data.append({
            "id": name,
            "appearances": appearances,
            "role": role,
            "gender": info.get("gender", "unknown"),
            "first_chapter": info.get("first_appeared_chapter", "?"),
            "last_chapter": info.get("last_chapter_visible", "?"),
            "relationships": info.get("relationships", {}),
            "aliases": info.get("aliases", []),
            "description": info.get("description", ""),
        })

    for name, node in graph.get("nodes", {}).items():
        if name not in node_ids:
            node_ids.add(name)
            nodes_data.append({
                "id": name,
                "appearances": node.get("appearance_count", 1),
                "role": (node.get("roles", ["unknown"]) or ["unknown"])[0].lower(),
                "gender": node.get("gender", "unknown"),
                "first_chapter": node.get("first_seen", "?"),
                "last_chapter": node.get("last_seen", "?"),
                "relationships": {},
                "aliases": node.get("aliases", []),
                "description": "",
            })

    edges_data = []
    for edge in graph.get("edges", []):
        src, tgt = edge.get("source"), edge.get("target")
        if src in node_ids and tgt in node_ids:
            edges_data.append({
                "source": src,
                "target": tgt,
                "type": edge.get("type", "unknown"),
                "strength": edge.get("strength", 5),
            })

    nodes_json = json.dumps(nodes_data, ensure_ascii=False)
    edges_json = json.dumps(edges_data, ensure_ascii=False)
    total_chapters = mem.get("total_chapters_processed", 0)
    title = mem.get("series_title", series_name)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>{title} — Character Memory Graph</title>
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{ background: #0d1117; color: #c9d1d9; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; overflow: hidden; }}
#header {{ position: fixed; top: 0; left: 0; right: 0; padding: 12px 20px; background: rgba(13,17,23,0.9); border-bottom: 1px solid #30363d; z-index: 10; display: flex; justify-content: space-between; align-items: center; }}
#header h1 {{ font-size: 16px; color: #58a6ff; }}
#header .stats {{ font-size: 13px; color: #8b949e; }}
#graph {{ width: 100vw; height: 100vh; }}
#panel {{ position: fixed; top: 50px; right: 0; width: 320px; background: #161b22; border-left: 1px solid #30363d; padding: 20px; height: calc(100vh - 50px); overflow-y: auto; transform: translateX(100%); transition: transform 0.3s; z-index: 5; }}
#panel.open {{ transform: translateX(0); }}
#panel h2 {{ color: #58a6ff; font-size: 18px; margin-bottom: 12px; }}
#panel .field {{ margin-bottom: 10px; }}
#panel .label {{ color: #8b949e; font-size: 11px; text-transform: uppercase; letter-spacing: 1px; }}
#panel .value {{ color: #c9d1d9; font-size: 14px; margin-top: 2px; }}
#panel .rel {{ background: #21262d; border-radius: 6px; padding: 8px 10px; margin: 4px 0; font-size: 13px; }}
#legend {{ position: fixed; bottom: 16px; left: 16px; background: rgba(22,27,34,0.9); border: 1px solid #30363d; border-radius: 8px; padding: 12px 16px; font-size: 12px; z-index: 10; }}
#legend .item {{ display: flex; align-items: center; gap: 8px; margin: 4px 0; }}
#legend .dot {{ width: 12px; height: 12px; border-radius: 50%; }}
.link {{ stroke-opacity: 0.4; }}
.link:hover {{ stroke-opacity: 1; }}
.node text {{ font-size: 11px; fill: #c9d1d9; pointer-events: none; text-anchor: middle; }}
</style>
</head>
<body>
<div id="header">
  <h1>{title}</h1>
  <div class="stats">{len(nodes_data)} characters &middot; {len(edges_data)} relationships &middot; {total_chapters} chapters</div>
</div>
<svg id="graph"></svg>
<div id="panel">
  <h2 id="p-name"></h2>
  <div class="field"><div class="label">Role</div><div class="value" id="p-role"></div></div>
  <div class="field"><div class="label">Gender</div><div class="value" id="p-gender"></div></div>
  <div class="field"><div class="label">Chapters</div><div class="value" id="p-chapters"></div></div>
  <div class="field"><div class="label">Appearances</div><div class="value" id="p-app"></div></div>
  <div class="field"><div class="label">Aliases</div><div class="value" id="p-aliases"></div></div>
  <div class="field"><div class="label">Description</div><div class="value" id="p-desc"></div></div>
  <div class="field"><div class="label">Relationships</div><div id="p-rels"></div></div>
</div>
<div id="legend">
  <div class="item"><div class="dot" style="background:#f0883e"></div> Protagonist</div>
  <div class="item"><div class="dot" style="background:#da3633"></div> Antagonist</div>
  <div class="item"><div class="dot" style="background:#58a6ff"></div> Supporting</div>
  <div class="item"><div class="dot" style="background:#8b949e"></div> Minor/Unknown</div>
</div>
<script src="https://d3js.org/d3.v7.min.js"></script>
<script>
const nodes = {nodes_json};
const links = {edges_json};
const roleColor = {{protagonist:'#f0883e',antagonist:'#da3633',supporting:'#58a6ff',major:'#58a6ff',minor:'#8b949e',unknown:'#8b949e'}};
const w = window.innerWidth, h = window.innerHeight;
const svg = d3.select('#graph').attr('width',w).attr('height',h);
const g = svg.append('g');
svg.call(d3.zoom().scaleExtent([0.2,5]).on('zoom', e => g.attr('transform', e.transform)));

const sim = d3.forceSimulation(nodes)
  .force('link', d3.forceLink(links).id(d=>d.id).distance(d => 120 - d.strength * 8))
  .force('charge', d3.forceManyBody().strength(-200))
  .force('center', d3.forceCenter(w/2, h/2))
  .force('collision', d3.forceCollide().radius(d => Math.sqrt(d.appearances)*6 + 20));

const link = g.append('g').selectAll('line').data(links).join('line')
  .attr('class','link').attr('stroke','#30363d').attr('stroke-width', d => Math.max(1, d.strength/3));

const linkLabel = g.append('g').selectAll('text').data(links).join('text')
  .attr('font-size','9px').attr('fill','#484f58').attr('text-anchor','middle')
  .text(d => d.type !== 'unknown' ? d.type : '');

const node = g.append('g').selectAll('g').data(nodes).join('g').attr('class','node')
  .call(d3.drag().on('start',(e,d)=>{{if(!e.active)sim.alphaTarget(0.3).restart();d.fx=d.x;d.fy=d.y;}})
    .on('drag',(e,d)=>{{d.fx=e.x;d.fy=e.y;}})
    .on('end',(e,d)=>{{if(!e.active)sim.alphaTarget(0);d.fx=null;d.fy=null;}}));

node.append('circle')
  .attr('r', d => Math.max(8, Math.sqrt(d.appearances)*5))
  .attr('fill', d => roleColor[d.role] || '#8b949e')
  .attr('stroke','#0d1117').attr('stroke-width',2)
  .style('cursor','pointer');

node.append('text').attr('dy', d => Math.max(8, Math.sqrt(d.appearances)*5) + 14).text(d=>d.id);

node.on('click', (e, d) => {{
  const p = document.getElementById('panel');
  p.classList.add('open');
  document.getElementById('p-name').textContent = d.id;
  document.getElementById('p-role').textContent = d.role;
  document.getElementById('p-gender').textContent = d.gender;
  document.getElementById('p-chapters').textContent = d.first_chapter + (d.last_chapter !== d.first_chapter ? ' → ' + d.last_chapter : '');
  document.getElementById('p-app').textContent = d.appearances;
  document.getElementById('p-aliases').textContent = (d.aliases||[]).join(', ') || '—';
  document.getElementById('p-desc').textContent = d.description || '—';
  const rels = document.getElementById('p-rels');
  rels.innerHTML = '';
  links.filter(l => l.source.id === d.id || l.target.id === d.id).forEach(l => {{
    const other = l.source.id === d.id ? l.target.id : l.source.id;
    const div = document.createElement('div');
    div.className = 'rel';
    div.textContent = other + ' — ' + l.type + ' (str: ' + l.strength + ')';
    rels.appendChild(div);
  }});
  const charRels = d.relationships || {{}};
  Object.entries(charRels).forEach(([k,v]) => {{
    if (!rels.querySelector('[data-r="'+k+'"]')) {{
      const div = document.createElement('div');
      div.className = 'rel'; div.dataset.r = k;
      div.textContent = k + ' — ' + v;
      rels.appendChild(div);
    }}
  }});
  if (!rels.children.length) rels.innerHTML = '<div class="rel">No known relationships</div>';
}});

svg.on('click', e => {{ if (e.target === svg.node()) document.getElementById('panel').classList.remove('open'); }});

sim.on('tick', () => {{
  link.attr('x1',d=>d.source.x).attr('y1',d=>d.source.y).attr('x2',d=>d.target.x).attr('y2',d=>d.target.y);
  linkLabel.attr('x',d=>(d.source.x+d.target.x)/2).attr('y',d=>(d.source.y+d.target.y)/2);
  node.attr('transform',d=>`translate(${{d.x}},${{d.y}})`);
}});
</script>
</body>
</html>"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    return output_path


def graph_to_context(series_name):
    graph = get_character_graph(series_name)
    lines = ["### CHARACTER RELATIONSHIP GRAPH:"]
    for edge in graph.get("edges", []):
        lines.append(
            f"- {edge['source']} --[{edge['type']} (str:{edge['strength']})]--> {edge['target']}"
        )
    connection_counts = {}
    for e in graph.get("edges", []):
        connection_counts[e["source"]] = connection_counts.get(e["source"], 0) + 1
        connection_counts[e["target"]] = connection_counts.get(e["target"], 0) + 1
    top = sorted(connection_counts.items(), key=lambda x: -x[1])[:3]
    if top:
        lines.append("Key characters by connection density:")
        for name, count in top:
            lines.append(f"- {name} ({count} relationships)")
    return "\n".join(lines)
