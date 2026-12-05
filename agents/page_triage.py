"""
5-Signal Page Triage & Boilerplate Bank for Manhwa Recap Pipeline.
Implements Section 3 of the Page Coverage and Screen Content Plan (Nov 25, 2026).

Signals per page:
1. Position: First or last page (prior only, never decisive alone).
2. Repeat: Perceptual hash match against human-approved `boilerplate_bank` or intra-chapter duplicate.
3. Text (OCR): Credit/URL/promo keywords vs story prose & dialogue.
4. Art: Panel/edge richness, speech-bubble/face presence vs flat banner/logo layout.
5. Shape: Width/height outlier relative to chapter median.

Recall-First Rule:
- A page is skipped ONLY when repeat/art/text signals agree it is non-story, or it matches the
  boilerplate bank, or it is blank/duplicate.
- Text-only prologue pages with narrative sentences are NEVER auto-skipped.
- When signals disagree, the page is NOT dropped; it creates a `review_items` card (kind='page').
"""

import os
import re
import json
import logging
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, asdict

import cv2
import numpy as np

from agents.unified_database import get_db_connection, compute_hash, DEFAULT_DB_PATH
from agents.ingest_engine import hamming_distance_hex
from agents.review_manager import ReviewManager

log = logging.getLogger("page_triage")

CREDIT_KEYWORDS = [
    "asura", "scans", "translator", "proofreader", "typesetter", "cleaner", "redrawer",
    "quality checker", "discord", "patreon", "ko-fi", "join us", "recruiting",
    "next chapter", "previous chapter", "read at", "bookmark", "support us",
    "http://", "https://", ".com", ".net", ".gg", "website", "novel updates"
]


@dataclass
class PageSignals:
    position_vote: str      # 'non_story_prior' | 'story_prior'
    repeat_vote: str        # 'boilerplate' | 'duplicate' | 'clean'
    text_vote: str          # 'credits' | 'story_prose' | 'empty'
    art_vote: str           # 'banner_like' | 'story_art' | 'blank'
    shape_vote: str         # 'outlier' | 'normal'
    ocr_text: str = ""
    details: Dict[str, Any] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class PageTriager:
    """
    Evaluates all pages in a chapter ledger (`pages` table), labels each page's kind,
    and routes ambiguous pages to `review_items` (kind='page').
    """
    def __init__(self, db_path: str = DEFAULT_DB_PATH, use_ocr: bool = True):
        self.db_path = db_path
        self.use_ocr = use_ocr
        self._ocr = None
        self.review_mgr = ReviewManager(db_path=db_path)

    def _get_ocr(self):
        if not self.use_ocr:
            return None
        if self._ocr is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
                self._ocr = RapidOCR()
            except Exception as e:
                log.warning(f"RapidOCR unavailable for triage ({e})")
                self._ocr = False
        return self._ocr if self._ocr is not False else None

    def _extract_ocr_text(self, img_bgr: np.ndarray) -> str:
        ocr = self._get_ocr()
        if not ocr:
            return ""
        try:
            # Downscale very tall images for fast triage OCR
            h, w = img_bgr.shape[:2]
            scale = min(1.0, 1000.0 / max(w, 1))
            sample = cv2.resize(img_bgr, (int(w * scale), int(h * scale))) if scale < 1.0 else img_bgr
            res, _ = ocr(sample)
            if not res:
                return ""
            return " ".join(str(item[1]) for item in res if len(item) >= 2)
        except Exception as e:
            log.debug(f"Triage OCR failed: {e}")
            return ""

    def add_to_boilerplate_bank(
        self,
        phash: str,
        kind: str,
        series: str = "",
        sample_path: str = "",
        approved_by: str = "human"
    ) -> None:
        if kind not in ("poster", "credits", "ad", "end_card", "blank"):
            return
        conn = get_db_connection(self.db_path)
        conn.execute("""
            INSERT OR REPLACE INTO boilerplate_bank (phash, kind, series, approved_by, sample_path)
            VALUES (?, ?, ?, ?, ?)
        """, (phash, kind, series, approved_by, sample_path))
        conn.commit()
        conn.close()

    def _check_boilerplate_bank(self, phash: str, max_dist: int = 5) -> Optional[str]:
        conn = get_db_connection(self.db_path)
        rows = conn.execute("SELECT phash, kind FROM boilerplate_bank").fetchall()
        conn.close()
        for r in rows:
            if hamming_distance_hex(phash, r["phash"]) <= max_dist:
                return r["kind"]
        return None

    def score_page(
        self,
        page: Dict[str, Any],
        total_pages: int,
        median_width: float,
        seen_phashes: List[str],
        ocr_text_override: Optional[str] = None
    ) -> Tuple[str, float, str, PageSignals]:
        """
        Evaluates the 5 signals and returns (kind, confidence, reason, signals).
        """
        idx = page["idx"]
        img_path = page.get("working_path") or page["path"]
        img = cv2.imread(img_path)
        if img is None:
            sigs = PageSignals("non_story_prior", "clean", "empty", "blank", "outlier", details={"error": "unreadable"})
            return "unknown", 0.0, "Unreadable image file; queued for review", sigs

        h, w = img.shape[:2]
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        # 1. Position signal (prior only)
        pos_vote = "non_story_prior" if (idx == 1 or idx == total_pages) else "story_prior"

        # 2. Repeat signal (boilerplate bank + intra-chapter duplicate)
        phash = page.get("phash", "")
        bank_kind = self._check_boilerplate_bank(phash)
        is_dup = any(hamming_distance_hex(phash, prev) <= 2 for prev in seen_phashes)
        if bank_kind:
            repeat_vote = "boilerplate"
        elif is_dup:
            repeat_vote = "duplicate"
        else:
            repeat_vote = "clean"

        # 3. Shape signal
        width_ratio = abs(w - median_width) / max(median_width, 1.0)
        shape_vote = "outlier" if width_ratio > 0.30 else "normal"

        # 4. Art signal (blankness, edge density, horizontal panel gutters, flat color dominance)
        std_val = float(np.std(gray))
        if std_val < 5.0:
            art_vote = "blank"
            edge_density = 0.0
            flat_ratio = 1.0
        else:
            edges = cv2.Canny(gray, 50, 150)
            edge_density = float(np.mean(edges > 0))
            # Check dominant solid background ratio via histogram peak
            hist = cv2.calcHist([gray], [0], None, [32], [0, 256]).flatten()
            flat_ratio = float(np.max(hist) / max(gray.size, 1))
            # Story art has higher edge complexity or lower single-color dominance
            if flat_ratio > 0.72 and edge_density < 0.045:
                art_vote = "banner_like"
            else:
                art_vote = "story_art"

        # 5. Text (OCR) signal
        ocr_text = ocr_text_override if ocr_text_override is not None else self._extract_ocr_text(img)
        lower_text = ocr_text.lower()
        credit_hits = [kw for kw in CREDIT_KEYWORDS if kw in lower_text]
        word_count = len(re.findall(r"[A-Za-z0-9']+", ocr_text))
        sentence_like = bool(re.search(r"[.!?]", ocr_text)) and word_count >= 5 and len(credit_hits) == 0

        if len(credit_hits) >= 2 or (len(credit_hits) >= 1 and word_count <= 25 and not sentence_like):
            text_vote = "credits"
        elif sentence_like or word_count >= 4:
            text_vote = "story_prose"
        else:
            text_vote = "empty"

        sigs = PageSignals(
            position_vote=pos_vote,
            repeat_vote=repeat_vote,
            text_vote=text_vote,
            art_vote=art_vote,
            shape_vote=shape_vote,
            ocr_text=ocr_text[:400],
            details={
                "std": round(std_val, 2),
                "edge_density": round(edge_density, 4),
                "flat_ratio": round(flat_ratio, 3),
                "credit_hits": credit_hits,
                "word_count": word_count
            }
        )

        # --- Recall-First Decision Logic ---
        if repeat_vote == "boilerplate":
            return bank_kind, 0.98, f"Matched boilerplate bank ({bank_kind})", sigs
        if repeat_vote == "duplicate":
            return "duplicate", 0.97, "Duplicate perceptual hash within chapter", sigs
        if art_vote == "blank":
            return "blank", 0.96, f"Blank/solid page (std={std_val:.2f})", sigs

        # Never auto-skip text-only prologue or story prose
        if text_vote == "story_prose" and art_vote == "story_art":
            return "story", 0.95, "Story art and narrative/dialogue text", sigs
        if text_vote == "story_prose" and len(credit_hits) == 0:
            # Text-only prologue / narration card -> keep as story!
            return "story", 0.88, "Narrative prose detected (preserved story page)", sigs

        # Auto-skip only when text AND art agree it is non-story (position alone NEVER skips)
        if text_vote == "credits" and art_vote == "banner_like":
            kind = "credits" if any(k in lower_text for k in ("translator", "proofreader", "typesetter", "scans", "asura")) else "ad"
            return kind, 0.92, f"Text ({credit_hits[:3]}) + banner-like art agree non-story", sigs

        if art_vote == "banner_like" and shape_vote == "outlier" and text_vote != "story_prose":
            return "poster", 0.86, "Banner-like art + shape outlier without story prose", sigs

        # Story art with no/minimal OCR text (silent action panel) -> keep as story
        if art_vote == "story_art" and text_vote == "empty" and shape_vote == "normal":
            return "story", 0.90, "Rich panel artwork (silent action page)", sigs

        # Signals disagree -> flag for human review, never drop silently
        return "unknown", 0.50, f"Ambiguous signals (pos={pos_vote}, text={text_vote}, art={art_vote}, shape={shape_vote})", sigs

    def triage_chapter(
        self,
        chapter_id: str,
        ocr_overrides: Optional[Dict[int, str]] = None
    ) -> Dict[str, Any]:
        """
        Triages all pages for `chapter_id` in the `pages` table.
        Updates `pages` rows and creates `review_items` cards (kind='page') for `unknown` pages.
        """
        conn = get_db_connection(self.db_path)
        pages = [
            dict(r) for r in conn.execute(
                "SELECT * FROM pages WHERE chapter_id = ? ORDER BY idx ASC", (chapter_id,)
            ).fetchall()
        ]
        conn.close()

        if not pages:
            return {"chapter_id": chapter_id, "total_pages": 0, "kept": 0, "skipped": 0, "review": 0}

        total_pages = len(pages)
        median_width = float(np.median([p["width"] for p in pages if p.get("width")]))
        seen_phashes: List[str] = []
        ocr_overrides = ocr_overrides or {}

        kept = 0
        skipped = 0
        review = 0
        results = []
        pending_cards = []

        conn = get_db_connection(self.db_path)
        for p in pages:
            override = ocr_overrides.get(p["idx"])
            kind, conf, reason, sigs = self.score_page(
                p, total_pages=total_pages, median_width=median_width,
                seen_phashes=seen_phashes, ocr_text_override=override
            )
            if p.get("phash"):
                seen_phashes.append(p["phash"])

            conn.execute("""
                UPDATE pages
                SET kind = ?, kind_conf = ?, decided_by = 'auto', reason = ?
                WHERE id = ?
            """, (kind, conf, reason, p["id"]))

            if kind == "story":
                kept += 1
            elif kind == "unknown":
                review += 1
                pending_cards.append({
                    "ref_id": p["id"],
                    "payload": {
                        "chapter_id": chapter_id,
                        "page_id": p["id"],
                        "idx": p["idx"],
                        "path": p.get("working_path") or p["path"],
                        "reason": reason,
                        "signals": sigs.to_dict()
                    }
                })
            else:
                skipped += 1

            results.append({"page_id": p["id"], "idx": p["idx"], "kind": kind, "conf": conf, "reason": reason})

        conn.commit()
        conn.close()

        for card in pending_cards:
            self.review_mgr.create_card(
                kind="page",
                ref_id=card["ref_id"],
                payload=card["payload"],
                impact=3.0
            )

        return {
            "chapter_id": chapter_id,
            "total_pages": total_pages,
            "kept": kept,
            "skipped": skipped,
            "review": review,
            "pages": results
        }


VISUAL_WATERMARK_RE = re.compile(
    r"(elftoon|madarascans|asurascans|reaperscans|flamescans|manhuaus|kunmanga|"
    r"discord\.gg|https?://|\.(com|net|org|gg|io)\b|read\s+at|join\s+our\s+discord)",
    re.IGNORECASE,
)


def clean_visual_watermarks(img_bgr: np.ndarray, ocr_engine: Any) -> np.ndarray:
    """Crop edge banners or Telea-inpaint inline scanlation watermarks."""
    h, w = img_bgr.shape[:2]
    out = img_bgr.copy()
    mask = np.zeros((h, w), dtype=np.uint8)
    top_crop = 0
    bottom_crop = h

    results, _ = ocr_engine(out)
    if not results:
        return out

    for item in results:
        if len(item) < 3:
            continue
        box, text, conf = item[0], item[1], float(item[2])
        if conf < 0.45 or not VISUAL_WATERMARK_RE.search(text or ""):
            continue
        pts = np.array(box, dtype=np.int32)
        y_min, y_max = int(pts[:, 1].min()), int(pts[:, 1].max())
        x_min, x_max = int(pts[:, 0].min()), int(pts[:, 0].max())

        if y_max <= int(h * 0.06):
            top_crop = max(top_crop, y_max + 4)
        elif y_min >= int(h * 0.94):
            bottom_crop = min(bottom_crop, y_min - 4)
        else:
            x1, y1 = max(0, x_min - 6), max(0, y_min - 6)
            x2, y2 = min(w, x_max + 6), min(h, y_max + 6)
            mask[y1:y2, x1:x2] = 255

    if np.count_nonzero(mask) > 0:
        out = cv2.inpaint(out, mask, inpaintRadius=5, flags=cv2.INPAINT_TELEA)

    if bottom_crop - top_crop >= int(h * 0.75):
        out = out[top_crop:bottom_crop, :]

    return out
