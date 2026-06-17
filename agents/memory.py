"""
V2 Project-level persistent memory for character profiles, chapter continuity, and plot state.
"""
import json
import os
import re
from datetime import datetime
from agents.common import load_config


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
    with open(memory_path(series_name), "w", encoding="utf-8") as f:
        json.dump(mem, f, indent=2)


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
    
    # 1. Update Character Catalog
    for name, char_info in chapter_data.get("new_characters", {}).items():
        if name not in mem["character_catalog"]:
            mem["character_catalog"][name] = {
                "first_appeared_chapter": chapter_number,
                "role": char_info.get("role", "Unknown"),
                "gender": char_info.get("gender", "Unknown"),
                "relationships": char_info.get("relationships", {})
            }
        
        # Merge dicts
        mem["character_catalog"][name].update(char_info)
        # Ensure relationships persist and merge
        if "relationships" in char_info:
            mem["character_catalog"][name]["relationships"] = {
                **mem["character_catalog"][name].get("relationships", {}),
                **char_info["relationships"]
            }
            
        mem["character_catalog"][name]["last_chapter_visible"] = chapter_number
        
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
