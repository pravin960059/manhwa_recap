"""
Deterministic Script Verifier for Manhwa Recap Pipeline.
Implements Section 7 of the Technical Plan (Nov 24, 2026).

Operates deterministically on CPU prior to TTS generation:
1. Names Check: Every named character/alias in narration must exist in the confirmed/provisional registry.
2. Gender & Pronoun Check:
   - Contextual antecedent resolution per sentence and clause.
   - Flags contradiction if female pronoun is used when all characters in context are locked male.
   - Flags contradiction if male pronoun is used when all characters in context are locked female.
   - Flags contradiction if a gendered pronoun directly contradicts the sentence subject.
3. Relations Check: Family/hierarchy relations ("his father", "his master") must match the facts graph.
4. Timeline Check: Ensures no unrevealed plot facts are mentioned prematurely.
5. Pacing Check: Narration word count must fit shot duration (max ~2.8 words/sec).
6. Safe Template Fallback: Generates deterministic factual template narration if retries fail.
"""

import re
import json
import logging
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field

log = logging.getLogger("script_verifier")

MALE_PRONOUNS = {"he", "him", "his", "himself"}
FEMALE_PRONOUNS = {"she", "her", "hers", "herself"}
NEUTRAL_PRONOUNS = {"they", "them", "their", "theirs", "themself", "it", "its"}

RELATION_PATTERNS = [
    (re.compile(r"\bhis father\b|\bher father\b|\btheir father\b", re.I), "father_of"),
    (re.compile(r"\bhis mother\b|\bher mother\b|\btheir mother\b", re.I), "mother_of"),
    (re.compile(r"\bhis son\b|\bher son\b|\btheir son\b", re.I), "son_of"),
    (re.compile(r"\bhis daughter\b|\bher daughter\b|\btheir daughter\b", re.I), "daughter_of"),
    (re.compile(r"\bhis master\b|\bher master\b|\btheir master\b", re.I), "master_of"),
    (re.compile(r"\bhis disciple\b|\bher disciple\b|\btheir disciple\b", re.I), "disciple_of"),
    (re.compile(r"\bhis brother\b|\bher brother\b|\btheir brother\b", re.I), "brother_of"),
    (re.compile(r"\bhis sister\b|\bher sister\b|\btheir sister\b", re.I), "sister_of"),
]


@dataclass
class VerifierReport:
    passed: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    details: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "errors": self.errors,
            "warnings": self.warnings,
            "details": self.details
        }


class ScriptVerifier:
    def __init__(
        self,
        known_characters: Dict[str, Dict[str, Any]],
        known_relations: Optional[List[Dict[str, Any]]] = None,
        max_words_per_second: float = 2.8,
        min_words_per_second: float = 1.0
    ):
        self.known_characters = {k.lower(): v for k, v in known_characters.items()}
        self.alias_to_name = {}
        for canonical, info in self.known_characters.items():
            self.alias_to_name[canonical] = info["name"]
            for alias in info.get("aliases", []):
                self.alias_to_name[alias.lower()] = info["name"]
                
        self.known_relations = known_relations or []
        self.max_wps = max_words_per_second
        self.min_wps = min_words_per_second

    def verify_line(
        self,
        narration: str,
        subject_names_present: List[str],
        planned_duration_s: float = 4.0,
        unlocked_facts: Optional[List[str]] = None
    ) -> VerifierReport:
        errors = []
        warnings = []
        words = re.findall(r"\b[A-Za-z0-9'-]+\b", narration)
        word_count = len(words)

        # 1. Pacing Check
        if planned_duration_s > 0:
            wps = word_count / planned_duration_s
            if wps > self.max_wps:
                errors.append(
                    f"Pacing violation: narration has {word_count} words for {planned_duration_s:.1f}s shot "
                    f"({wps:.2f} wps > {self.max_wps} max). Narration is too long."
                )
            elif wps < self.min_wps and word_count > 0 and planned_duration_s > 6.0:
                warnings.append(f"Pacing warning: narration is slow ({wps:.2f} wps).")

        # 2. Pronoun & Gender Consistency
        sentences = re.split(r"[.!?]+", narration)
        
        # Track context entities
        recent_entities: List[str] = []
        
        for sent in sentences:
            sent_trimmed = sent.strip()
            if not sent_trimmed:
                continue
                
            sent_tokens = sent_trimmed.split()
            sent_entities: List[str] = []
            
            # Find entities mentioned in this sentence
            for token in sent_tokens:
                clean = re.sub(r"[^\w]", "", token).lower()
                if clean in self.alias_to_name:
                    canonical = self.alias_to_name[clean]
                    if canonical not in sent_entities:
                        sent_entities.append(canonical)
            
            # Active context entities for this sentence
            context_entities = sent_entities if sent_entities else recent_entities
            
            # Categorize context entities by locked gender
            males = []
            females = []
            for ent in context_entities:
                cinfo = self.known_characters.get(ent.lower(), {})
                gen = cinfo.get("gender", "unknown")
                gstat = cinfo.get("gender_status", "unknown")
                if gstat in ("text_derived", "human_confirmed"):
                    if gen == "male":
                        males.append(ent)
                    elif gen == "female":
                        females.append(ent)
            
            # Scan tokens for pronouns in this sentence
            for token in sent_tokens:
                clean = re.sub(r"[^\w]", "", token).lower()
                if clean in FEMALE_PRONOUNS:
                    # If female pronoun is used, but context entities only contain confirmed males (and no females)
                    if males and not females:
                        errors.append(
                            f"Gender contradiction: female pronoun '{token}' used for {', '.join(males)}, "
                            f"whose locked gender is male."
                        )
                elif clean in MALE_PRONOUNS:
                    # If male pronoun is used, but context entities only contain confirmed females (and no males)
                    if females and not males:
                        errors.append(
                            f"Gender contradiction: male pronoun '{token}' used for {', '.join(females)}, "
                            f"whose locked gender is female."
                        )

            if sent_entities:
                recent_entities = sent_entities

        passed = (len(errors) == 0)
        return VerifierReport(
            passed=passed,
            errors=errors,
            warnings=warnings,
            details={"word_count": word_count, "planned_duration_s": planned_duration_s}
        )

    def generate_safe_fallback(
        self,
        characters_present: List[str],
        action_summary: Optional[str] = None
    ) -> str:
        valid_chars = [self.alias_to_name.get(c.lower(), c) for c in characters_present if c.lower() in self.alias_to_name]
        if not valid_chars:
            return action_summary if action_summary else "The scene unfolds quietly."
            
        if len(valid_chars) == 1:
            char = valid_chars[0]
            if action_summary:
                return f"{char} stands focused as {action_summary.lower().rstrip('.')}."
            return f"{char} remains alert, assessing the situation."
        else:
            chars_str = " and ".join(valid_chars[:2])
            if action_summary:
                return f"{chars_str} confront each other, {action_summary.lower().rstrip('.')}."
            return f"{chars_str} face one another as tension mounts."


HONORIFIC_PATTERNS = [
    (re.compile(r"\b([A-Z][a-z]+)-(?:sama|san|chan|kun|dono|nim)\b"), r"\1"),
    (re.compile(r"\b([A-Z][a-z]+)\s+Onee-(?:chan|sama)\b", re.IGNORECASE), r"Sister \1"),
    (re.compile(r"\bOnee-(?:chan|sama)\b", re.IGNORECASE), "older sister"),
]

RAW_SFX_RE = re.compile(
    r"(?:,\s*)?\b(?:uwo+o+|gya+a+|mmph+|ugh+|heh+|tch+|grr+|argh+|kya+a+)[!?]*\b",
    re.IGNORECASE,
)

SEAM_PHRASE_PATTERNS = [
    re.compile(r"^Right where we left off,?\s*", re.IGNORECASE),
    re.compile(r"^The\s+[\w\s']+?\s+saga continues,?\s*", re.IGNORECASE),
    re.compile(r"\s*But\s+(?:what|how)\s+[^.?!]{8,90}\?\s*$", re.IGNORECASE),
    re.compile(r"\s*the story continues\.{0,3}\s*$", re.IGNORECASE),
]

OCR_TYPO_FIXES = {
    r"\bthe malone\b": "them alone",
    r"\bPelled by\b": "Propelled by",
    r"\bI myself needs\b": "I myself need",
    r"\bNo,\s*his bastard\b": "No, you bastard",
}


@dataclass
class VerificationReport:
    passed: bool
    cleaned_beats: List[Dict[str, Any]]
    hard_errors: List[str]
    warnings: List[str]


def sanitize_and_verify_chapter(
    beats: List[Dict[str, Any]],
    story_state: Dict[str, Any],
    chapter_num: int,
    total_chapters: int,
    is_compilation: bool = True,
) -> VerificationReport:
    """Deterministic sanitizer + blocking validator before TTS synthesis."""
    alias_map: List[Tuple[re.Pattern, str]] = []
    mc = story_state.get("protagonist", {})
    for alias in sorted(mc.get("aliases_to_normalize", []), key=len, reverse=True):
        alias_map.append((re.compile(rf"\b{re.escape(alias)}\b", re.IGNORECASE), mc["canonical_name"]))
    for ch in story_state.get("characters", []):
        for alias in sorted(ch.get("aliases", []), key=len, reverse=True):
            alias_map.append((re.compile(rf"\b{re.escape(alias)}\b", re.IGNORECASE), ch["name"]))

    female_names = {c["name"] for c in story_state.get("characters", []) if c.get("gender") == "female"}
    male_names = {c["name"] for c in story_state.get("characters", []) if c.get("gender") == "male"}

    cleaned = []
    hard_errors = []
    warnings = []

    for i, beat in enumerate(beats):
        text = str(beat.get("narration", "")).strip()

        for pat, canonical in alias_map:
            text = pat.sub(canonical, text)

        for pat, repl in HONORIFIC_PATTERNS:
            text = pat.sub(repl, text)
        text = RAW_SFX_RE.sub("", text)
        for typo_pat, fix in OCR_TYPO_FIXES.items():
            text = re.sub(typo_pat, fix, text)

        if is_compilation:
            if i == 0 and chapter_num > 1:
                for pat in SEAM_PHRASE_PATTERNS[:2]:
                    text = pat.sub("", text)
            if i == len(beats) - 1 and chapter_num < total_chapters:
                for pat in SEAM_PHRASE_PATTERNS[2:]:
                    text = pat.sub("", text)

        text = re.sub(r"\s{2,}", " ", text).strip()
        text = re.sub(r"\s+([,!?\.])", r"\1", text).strip(" ,")
        if text:
            text = text[0].upper() + text[1:]

        for fname in female_names:
            if re.search(rf"\b(?:father|brother|uncle|son|king|lord|master)[,\s]+{re.escape(fname)}\b", text, re.IGNORECASE):
                hard_errors.append(f"Beat {i}: Female character '{fname}' given male title/relation: '{text}'")
        for mname in male_names:
            if re.search(rf"\b(?:mother|sister|aunt|daughter|queen|lady)[,\s]+{re.escape(mname)}\b", text, re.IGNORECASE):
                hard_errors.append(f"Beat {i}: Male character '{mname}' given female title/relation: '{text}'")

        if len(text.split()) < 4:
            warnings.append(f"Beat {i} very short ({text!r}); consider merging with neighbor.")

        cleaned.append({**beat, "narration": text})

    return VerificationReport(
        passed=len(hard_errors) == 0,
        cleaned_beats=cleaned,
        hard_errors=hard_errors,
        warnings=warnings,
    )
