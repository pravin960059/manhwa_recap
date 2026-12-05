"""
Screen Layout Director, Vertical 9:16 Framing, Dynamic Captions & Safe Overlays.
Implements Sections 6, 7, and 8 of the Page Coverage and Screen Content Plan (Nov 25, 2026).

Features:
1. Importance Scoring & Treatment:
   - Scores shots from dialogue, character count, new character/form, panel height, and action cues.
2. Layout Selection & Screen Fill:
   - Supports both '9:16' (1080x1920 vertical phone) and '16:9' (1920x1080).
   - Templates: 'vertical_9_16', 'full_frame', 'panel_sidebar', 'pair'.
3. Dynamic Captions (.ass + .srt):
   - Large, 2-line max phone-readable captions with key-word emphasis in step with narration.
   - Safe lower margin on 9:16 (>= 280px) so Shorts/Reels UI buttons never cover captions.
4. Collision-Free On-Screen Overlays:
   - Name tags, dialogue cards, and progress strip.
   - Never covers detected character/face/bubble boxes; moves to free region or drops tag.
   - Max 3 overlays per frame, contrast-aware text/background colors.
"""

import os
import re
import json
import logging
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field, asdict

import cv2
import numpy as np

log = logging.getLogger("layout_caption_engine")


@dataclass
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h

    def intersects(self, other: "Rect", pad: int = 8) -> bool:
        return not (
            self.x2 + pad <= other.x
            or other.x2 + pad <= self.x
            or self.y2 + pad <= other.y
            or other.y2 + pad <= self.y
        )


@dataclass
class OverlaySpec:
    kind: str       # 'name_tag' | 'dialogue_card' | 'progress' | 'scene_chip'
    text: str
    rect: Rect
    start_s: float = 0.0
    end_s: float = 2.5
    speaker: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "rect": asdict(self.rect),
            "start_s": self.start_s,
            "end_s": self.end_s,
            "speaker": self.speaker
        }


@dataclass
class LayoutDecision:
    layout: str             # 'vertical_9_16' | 'full_frame' | 'panel_sidebar' | 'pair'
    out_w: int
    out_h: int
    art_rect: Rect          # Region where panel art is drawn in output frame
    screen_fill: float      # Share of output frame showing story art [0..1]
    importance: float
    treatment: str          # 'dialogue_heavy' | 'action' | 'establishing_tall' | 'low_value'


def compute_shot_importance(
    dialogue_count: int = 0,
    char_count: int = 0,
    new_char_or_form: bool = False,
    panel_w: int = 800,
    panel_h: int = 1000,
    ocr_word_count: int = 0,
    has_action_cue: bool = False
) -> Tuple[float, str]:
    """
    Scores shot importance in [0, 1] and assigns treatment.
    """
    score = 0.20
    if dialogue_count > 0:
        score += 0.25
    if char_count >= 1:
        score += min(0.20, 0.10 * char_count)
    if new_char_or_form:
        score += 0.20
    if has_action_cue:
        score += 0.15
    if ocr_word_count >= 6:
        score += 0.10
    score = round(min(1.0, score), 3)

    aspect_tall = (panel_h / max(panel_w, 1)) > 1.45
    if dialogue_count > 0 and ocr_word_count >= 4:
        treatment = "dialogue_heavy"
    elif has_action_cue:
        treatment = "action"
    elif aspect_tall:
        treatment = "establishing_tall"
    elif score < 0.35:
        treatment = "low_value"
    else:
        treatment = "dialogue_heavy" if char_count > 0 else "establishing_tall"

    return score, treatment


def select_layout(
    panel_w: int,
    panel_h: int,
    profile: str = "9:16",
    treatment: str = "establishing_tall",
    importance: float = 0.6,
    has_dialogue_card: bool = False
) -> LayoutDecision:
    """
    Selects frame layout template from panel shape and target profile ('9:16' or '16:9').
    """
    if profile == "9:16":
        out_w, out_h = 1080, 1920
        # Virtual camera fills the 9:16 vertical canvas for full-screen phone viewing
        art_rect = Rect(0, 0, out_w, out_h)
        return LayoutDecision(
            layout="vertical_9_16",
            out_w=out_w,
            out_h=out_h,
            art_rect=art_rect,
            screen_fill=1.0,
            importance=importance,
            treatment=treatment
        )

    # 16:9 Horizontal layout selection
    out_w, out_h = 1920, 1080
    aspect = panel_w / max(float(panel_h), 1.0)

    if aspect >= 1.3:
        # Wide or square -> full frame
        return LayoutDecision(
            layout="full_frame",
            out_w=out_w, out_h=out_h,
            art_rect=Rect(0, 0, out_w, out_h),
            screen_fill=1.0,
            importance=importance,
            treatment=treatment
        )

    if has_dialogue_card and treatment == "dialogue_heavy":
        # Panel + sidebar (art scaled to frame height on left, card on right; minimum 960px art width)
        art_w = min(1240, int(round(out_h * aspect)))
        if art_w >= 960:
            fill = round((art_w * out_h) / float(out_w * out_h), 3)
            return LayoutDecision(
                layout="panel_sidebar",
                out_w=out_w, out_h=out_h,
                art_rect=Rect(0, 0, art_w, out_h),
                screen_fill=fill,
                importance=importance,
                treatment=treatment
            )

    # Default fallback: full frame (virtual camera pans/zooms across full 1920x1080)
    return LayoutDecision(
        layout="full_frame",
        out_w=out_w, out_h=out_h,
        art_rect=Rect(0, 0, out_w, out_h),
        screen_fill=1.0,
        importance=importance,
        treatment=treatment
    )


def place_overlays_safely(
    out_w: int,
    out_h: int,
    protected_boxes: List[Rect],
    candidates: List[Tuple[str, str, float, float]],
    profile: str = "9:16",
    max_overlays: int = 3
) -> List[OverlaySpec]:
    """
    Places up to `max_overlays` overlays without colliding with any detected
    character box or speech bubble. Moves colliding overlays to free slots or drops tags.
    `candidates`: list of (kind, text, start_s, end_s).
    """
    bottom_margin = 300 if profile == "9:16" else 130
    top_margin = 70 if profile == "9:16" else 40
    side_margin = 40

    # Candidate anchor slots around frame perimeter
    def _slots_for_kind(kind: str, bw: int, bh: int) -> List[Rect]:
        if kind == "progress":
            return [
                Rect(side_margin, top_margin, bw, bh),
                Rect(out_w - bw - side_margin, top_margin, bw, bh),
            ]
        if kind == "dialogue_card":
            return [
                Rect((out_w - bw) // 2, top_margin + 60, bw, bh),
                Rect(side_margin, out_h - bottom_margin - bh, bw, bh),
                Rect(side_margin, top_margin + 60, bw, bh),
            ]
        # name_tag / scene_chip
        return [
            Rect(side_margin, top_margin + 65, bw, bh),
            Rect(out_w - bw - side_margin, top_margin + 65, bw, bh),
            Rect(side_margin, out_h - bottom_margin - bh - 10, bw, bh),
            Rect(out_w - bw - side_margin, out_h - bottom_margin - bh - 10, bw, bh),
        ]

    placed: List[OverlaySpec] = []
    occupied: List[Rect] = list(protected_boxes)

    for kind, text, start_s, end_s in candidates:
        if len(placed) >= max_overlays:
            break
        if kind == "progress":
            bw, bh = min(440, out_w - 2 * side_margin), 44
        elif kind == "dialogue_card":
            bw, bh = min(680, out_w - 2 * side_margin), 110
        else:
            bw, bh = min(340, max(180, len(text) * 18 + 36)), 52

        chosen_rect: Optional[Rect] = None
        for slot in _slots_for_kind(kind, bw, bh):
            # Stay inside safe frame bounds
            if slot.x < 0 or slot.y < 0 or slot.x2 > out_w or slot.y2 > out_h - (bottom_margin if kind != "progress" else 40):
                continue
            if not any(slot.intersects(occ, pad=6) for occ in occupied):
                chosen_rect = slot
                break

        if chosen_rect is not None:
            placed.append(OverlaySpec(kind=kind, text=text, rect=chosen_rect, start_s=start_s, end_s=end_s))
            occupied.append(chosen_rect)
        else:
            log.debug(f"Dropped overlay '{kind}' ({text[:20]}) due to collision with protected boxes")

    return placed


def draw_overlays_on_frame(frame: np.ndarray, overlays: List[OverlaySpec], t_s: float) -> np.ndarray:
    """
    Draws active overlays for timestamp `t_s` with contrast-aware colors.
    """
    active = [ov for ov in overlays if ov.start_s <= t_s <= ov.end_s]
    if not active:
        return frame

    out = frame.copy()
    h, w = out.shape[:2]
    for ov in active:
        r = ov.rect
        x1, y1 = max(0, r.x), max(0, r.y)
        x2, y2 = min(w, r.x2), min(h, r.y2)
        if x2 <= x1 or y2 <= y1:
            continue

        # Contrast check against underlying patch
        patch = out[y1:y2, x1:x2]
        mean_luma = float(np.mean(patch)) if patch.size > 0 else 128.0
        # Semi-transparent pill background
        bg_color = (20, 22, 30) if mean_luma > 90 else (245, 245, 250)
        fg_color = (255, 255, 255) if mean_luma > 90 else (20, 22, 30)
        accent = (0, 215, 255)  # Gold/amber BGR

        overlay_layer = out.copy()
        cv2.rectangle(overlay_layer, (x1, y1), (x2, y2), bg_color, -1)
        cv2.addWeighted(overlay_layer, 0.78, out, 0.22, 0, out)
        cv2.rectangle(out, (x1, y1), (x2, y2), accent, 2)

        font_scale = 0.65 if ov.kind == "progress" else 0.75
        cv2.putText(
            out, ov.text[:48], (x1 + 14, y1 + int((y2 - y1) * 0.65)),
            cv2.FONT_HERSHEY_SIMPLEX, font_scale, fg_color, 2, cv2.LINE_AA
        )
    return out


def _fmt_ass_time(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _fmt_srt_time(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_dynamic_captions(
    timeline_entries: List[Dict[str, Any]],
    ass_out_path: str,
    srt_out_path: Optional[str] = None,
    profile: str = "9:16"
) -> Tuple[str, Optional[str]]:
    """
    Builds dynamic word-emphasized .ass captions (and optional .srt) from verified shot timelines.
    `timeline_entries`: [{'narration': str, 'start_s': float, 'end_s': float, 'highlight_words': [...]}, ...]
    - Vertical 9:16: 1080x1920, large bold font, MarginV=340 (above phone action buttons), 2 lines max.
    - Horizontal 16:9: 1920x1080, MarginV=75.
    """
    play_w, play_h = (1080, 1920) if profile == "9:16" else (1920, 1080)
    font_size = 76 if profile == "9:16" else 56
    margin_v = 340 if profile == "9:16" else 75
    max_chars_per_phrase = 28 if profile == "9:16" else 48

    ass_header = f"""[Script Info]
Title: Manhwa Recap Dynamic Captions
ScriptType: v4.00+
PlayResX: {play_w}
PlayResY: {play_h}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,{font_size},&H00FFFFFF,&H0000D7FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,45,45,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ass_events: List[str] = []
    srt_blocks: List[str] = []
    srt_idx = 1

    for entry in timeline_entries:
        text = (entry.get("narration") or "").strip()
        if not text:
            continue
        t_start = float(entry["start_s"])
        t_end = float(entry["end_s"])
        total_dur = max(0.3, t_end - t_start)

        words = text.split()
        if not words:
            continue

        # Chunk into short 2-line-friendly phrases
        phrases: List[List[str]] = []
        cur_phrase: List[str] = []
        cur_len = 0
        for w in words:
            if cur_len + len(w) + 1 > max_chars_per_phrase and cur_phrase:
                phrases.append(cur_phrase)
                cur_phrase = [w]
                cur_len = len(w)
            else:
                cur_phrase.append(w)
                cur_len += len(w) + 1
        if cur_phrase:
            phrases.append(cur_phrase)

        total_chars = max(1, sum(len(" ".join(ph)) for ph in phrases))
        cursor_t = t_start

        for ph in phrases:
            ph_text = " ".join(ph)
            ph_dur = total_dur * (len(ph_text) / total_chars)
            ph_end = min(t_end, cursor_t + ph_dur)

            # Build karaoke word emphasis tags (\kf<centiseconds>) + accent color
            # Keywords (capitalized names or >6 chars) get gold accent highlight
            karaoke_tokens = []
            ph_chars = max(1, sum(len(w) for w in ph))
            for w in ph:
                cs = max(8, int(round((ph_dur * (len(w) / ph_chars)) * 100)))
                is_key = (w[0].isupper() and len(w) >= 3) or len(re.sub(r"[^A-Za-z]", "", w)) >= 7
                if is_key:
                    karaoke_tokens.append(f"{{\\kf{cs}\\c&H00D7FF&}}{w}{{\\c&HFFFFFF&}}")
                else:
                    karaoke_tokens.append(f"{{\\kf{cs}}}{w}")

            ass_line = f"Dialogue: 0,{_fmt_ass_time(cursor_t)},{_fmt_ass_time(ph_end)},Default,,0,0,0,,{' '.join(karaoke_tokens)}"
            ass_events.append(ass_line)

            srt_blocks.append(f"{srt_idx}\n{_fmt_srt_time(cursor_t)} --> {_fmt_srt_time(ph_end)}\n{ph_text}\n")
            srt_idx += 1
            cursor_t = ph_end

    os.makedirs(os.path.dirname(ass_out_path) if os.path.dirname(ass_out_path) else ".", exist_ok=True)
    with open(ass_out_path, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(ass_events) + "\n")

    if srt_out_path:
        os.makedirs(os.path.dirname(srt_out_path) if os.path.dirname(srt_out_path) else ".", exist_ok=True)
        with open(srt_out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(srt_blocks))

    return ass_out_path, srt_out_path
