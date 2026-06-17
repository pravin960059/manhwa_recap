"""
Manhwa Domain MCP Tools (Python-native — function-calling schemas for NIM LLM).
These define the tool/function definitions passed to OpenAI-compatible API calls,
enabling structured output extraction from the LLM instead of raw text prompts.
"""

MANHWA_SCRIPT_TOOL = {
    "type": "function",
    "function": {
        "name": "generate_manhwa_recap_script",
        "description": "Generate a complete panel-by-panel manhwa recap script with character names, tone per panel, pacing, and skip flags for credits/recap panels.",
        "parameters": {
            "type": "object",
            "properties": {
                "story_overview": {
                    "type": "string",
                    "description": "A 1-2 sentence overview of the entire story so far (for returning viewers catching up). Include the protagonist's name, world setting, and current arc.",
                    "maxLength": 200
                },
                "hook": {
                    "type": "string",
                    "description": "A single-sentence viral hook for this chapter (first ~3 seconds). Must create a curiosity gap, pattern interrupt, or stakes-first opener. Examples: 'The moment his own guild betrayed him...' or 'Three things just happened that change everything.'"
                },
                "hook_style": {
                    "type": "string",
                    "enum": ["curiosity_gap", "pattern_interrupt", "stakes_first", "premise", "quote"],
                    "description": "The hook psychology strategy: curiosity_gap=unanswered question, pattern_interrupt=unexpected twist, stakes_first=what's at risk, premise=core concept, quote=character line."
                },
                "chapter_summary": {
                    "type": "string",
                    "description": "A 1-sentence summary of what happens this chapter specifically. Used only if a recap is needed."
                },
                "panels": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "panel_number": {
                                "type": "integer",
                                "description": "The panel number from the source (1-indexed)"
                            },
                            "narration_text": {
                                "type": "string",
                                "description": "Narration for this panel. 1-3 tight sentences. Prioritize stakes, motivation, and consequence over description. Every speech bubble, thought bubble, and onomatopoeia must be woven into the flow naturally."
                            },
                            "characters_present": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "List of character names appearing in this panel (use proper names, not pronouns)."
                            },
                            "tone": {
                                "type": "string",
                                "enum": ["dramatic", "action", "suspenseful", "humorous", "tense", "sad", "romantic", "neutral", "epic"],
                                "description": "The emotional tone/style for this panel's narration."
                            },
                            "pacing": {
                                "type": "string",
                                "enum": ["fast", "medium", "slow"],
                                "description": "Narration pace: fast=short punchy (action/suspense), medium=balanced, slow=flowing (emotional/dramatic reveals)."
                            },
                            "skip": {
                                "type": "boolean",
                                "description": "Set to true if this panel is a credit page, recap page, author note, staff list, or any non-story-content page."
                            },
                            "skip_reason": {
                                "type": "string",
                                "description": "If skip=true, briefly explain why (e.g., 'credit page', 'recap panel', 'author note')."
                            },
                            "cliffhanger": {
                                "type": "boolean",
                                "description": "Set to true if this panel ends on a cliffhanger or major reveal."
                            }
                        },
                        "required": ["panel_number", "narration_text", "tone", "skip", "characters_present"]
                    },
                    "description": "Panel-by-panel narration script. Target ~800-1200 words total for a ~5 min video."
                },
                "characters": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Character's full name"},
                            "designation": {"type": "string", "description": "Title/rank/role (e.g., Commander, Guild Master, The Regressor)"},
                            "role": {"type": "string", "description": "Story role (protagonist, antagonist, side character, mentor, etc.)"},
                            "personality": {"type": "string", "description": "Personality traits in 3-5 words"},
                            "first_appearance_panel": {"type": "integer", "description": "Panel number where this character first appears"}
                        },
                        "required": ["name"]
                    },
                    "description": "Characters appearing in this chapter with their designations."
                },
                "next_chapter_hook": {
                    "type": "string",
                    "description": "A 1-sentence cliffhanger/preview for the next chapter to keep viewers watching. Only include if the chapter ends on a cliffhanger."
                }
            },
            "required": ["hook", "panels", "characters"]
        }
    }
}

CHARACTER_EXTRACTION_TOOL = {
    "type": "function",
    "function": {
        "name": "extract_characters",
        "description": "Extract character names, designations, and relationships from OCR text.",
        "parameters": {
            "type": "object",
            "properties": {
                "characters": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "aliases": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Alternate names/titles this character goes by"
                            },
                            "designation": {"type": "string"},
                            "role": {"type": "string"},
                            "personality": {"type": "string"},
                            "relationship_to_protagonist": {"type": "string"}
                        },
                        "required": ["name"]
                    }
                }
            },
            "required": ["characters"]
        }
    }
}

PANEL_ANALYSIS_TOOL = {
    "type": "function",
    "function": {
        "name": "analyze_panels",
        "description": "Analyze which panels should be skipped (credits, recaps) and which adjacent panels should be merged (split images).",
        "parameters": {
            "type": "object",
            "properties": {
                "panel_decisions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "panel_number": {"type": "integer"},
                            "action": {
                                "type": "string",
                                "enum": ["keep", "skip", "merge_with_next"],
                                "description": "keep=include in video, skip=remove, merge_with_next=combine with the following panel"
                            },
                            "reason": {"type": "string", "description": "Why this action was chosen"}
                        },
                        "required": ["panel_number", "action"]
                    }
                }
            },
            "required": ["panel_decisions"]
        }
    }
}


def get_script_generation_tools():
    """Return list of tool definitions for script generation function calling."""
    return [MANHWA_SCRIPT_TOOL]


def get_character_extraction_tools():
    """Return tool definitions for character extraction."""
    return [CHARACTER_EXTRACTION_TOOL]


def get_panel_analysis_tools():
    """Return tool definitions for panel analysis."""
    return [PANEL_ANALYSIS_TOOL]
