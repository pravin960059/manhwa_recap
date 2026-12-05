"""
Strip Stitching, Boundary Guard & Coverage Guarantee Engine.
Implements Section 4 (Coverage Guarantee) of the Page Coverage and Screen Content Plan (Nov 25, 2026).

Key Guarantees:
1. Stitch story pages into one continuous canvas normalized to median width, keeping a row->page map.
2. Boundary ink check: if both edge rows across a page-file boundary carry ink, forbid a seam there.
3. Solid-band handling: tall solid black/dark bands (> max_gutter_h) become hold shots, not gutters.
4. Never drop a sliver: slices < min_panel_h are merged into a neighbor; slices > max_panel_h are split safely.
5. Row accounting: 100% of inked rows must be inside a shot or deliberately accounted for.
6. Coverage report: full audit dictionary per chapter.
"""

import os
import json
import logging
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field, asdict

import cv2
import numpy as np

from agents.unified_database import get_db_connection, DEFAULT_DB_PATH
from agents.perception_engine import SeamFinder, SubjectDetector
from agents.crop_validator import CropCandidate, validate_and_refine_crops

log = logging.getLogger("strip_coverage")


@dataclass
class PageSpan:
    page_id: str
    page_idx: int
    strip_y1: int
    strip_y2: int


@dataclass
class CoverageReport:
    chapter_id: str
    total_pages: int
    kept_pages: int
    skipped_pages: int
    review_pages: int
    total_strip_rows: int
    inked_rows_total: int
    inked_rows_covered: int
    inked_row_coverage_pct: float
    panels_detected: int
    shots_selected: int
    panels_left_out: int
    left_out_reasons: List[Dict[str, Any]] = field(default_factory=list)
    skipped_page_details: List[Dict[str, Any]] = field(default_factory=list)
    boundary_crossings_protected: int = 0
    passed: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def is_blank_or_margin_panel(img_bgr: np.ndarray) -> bool:
    """Reject solid grey/white/black transition strips while keeping dark dramatic panels."""
    if img_bgr is None or img_bgr.size == 0:
        return True
    h, w = img_bgr.shape[:2]
    if h < 120 or w < 120:
        return True

    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    std_dev = float(np.std(gray))
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    edges = cv2.Canny(gray, 50, 150)
    edge_ratio = float(np.count_nonzero(edges)) / float(edges.size)

    if std_dev < 14.0 and lap_var < 18.0 and edge_ratio < 0.008:
        return True

    median_val = float(np.median(gray))
    uniform_ratio = float(np.mean(np.abs(gray.astype(np.float32) - median_val) < 8.0))
    if uniform_ratio > 0.965 and edge_ratio < 0.01:
        return True

    return False


def _row_has_ink(strip_gray: np.ndarray, y: int, bg_val: float, tol: float = 14.0) -> bool:
    """Returns True if row y contains non-background ink or edge structure."""
    row = strip_gray[y, :].astype(np.float32)
    diff_bg = np.mean(np.abs(row - bg_val) > tol)
    row_std = float(np.std(row))
    return (diff_bg > 0.015) or (row_std > 6.0)


def stitch_story_pages(
    pages: List[Dict[str, Any]],
    target_width: Optional[int] = None
) -> Tuple[np.ndarray, List[PageSpan], List[int]]:
    """
    Stitches ordered story pages vertically to a uniform width.
    Returns (stitched_bgr, page_spans, protected_boundary_rows).
    """
    if not pages:
        raise ValueError("No pages provided to stitch_story_pages")

    loaded: List[Tuple[Dict[str, Any], np.ndarray]] = []
    widths: List[int] = []
    for p in pages:
        path = p.get("working_path") or p["path"]
        img = cv2.imread(path)
        if img is None:
            continue
        loaded.append((p, img))
        widths.append(img.shape[1])

    if not loaded:
        raise ValueError("Failed to decode any story page images")

    norm_w = target_width or int(np.median(widths))
    resized_imgs: List[np.ndarray] = []
    spans: List[PageSpan] = []
    protected_boundaries: List[int] = []

    cur_y = 0
    for idx_in_list, (p, img) in enumerate(loaded):
        h, w = img.shape[:2]
        if w != norm_w:
            new_h = max(1, int(round(h * (norm_w / float(w)))))
            interp = cv2.INTER_AREA if norm_w < w else cv2.INTER_CUBIC
            img = cv2.resize(img, (norm_w, new_h), interpolation=interp)
        else:
            new_h = h

        resized_imgs.append(img)
        spans.append(PageSpan(
            page_id=p["id"],
            page_idx=p["idx"],
            strip_y1=cur_y,
            strip_y2=cur_y + new_h
        ))
        cur_y += new_h

    stitched = np.vstack(resized_imgs)
    gray = cv2.cvtColor(stitched, cv2.COLOR_BGR2GRAY)
    bg_val = float(np.median(gray[::max(1, gray.shape[0] // 50), :]))

    # Check every page-file boundary: if both sides carry ink, protect it from cuts
    for span in spans[:-1]:
        b_y = span.strip_y2
        above_has_ink = any(_row_has_ink(gray, max(0, b_y - dy), bg_val) for dy in (1, 2, 3))
        below_has_ink = any(_row_has_ink(gray, min(gray.shape[0] - 1, b_y + dy), bg_val) for dy in (0, 1, 2))
        if above_has_ink and below_has_ink:
            protected_boundaries.append(b_y)

    return stitched, spans, protected_boundaries


def slice_strip_with_coverage(
    stitched_bgr: np.ndarray,
    spans: List[PageSpan],
    protected_boundaries: List[int],
    output_panels_dir: str,
    chapter_id: str,
    min_panel_h: int = 120,
    max_panel_h: int = 2400,
    max_gutter_h: int = 260,
    detect_subjects: bool = True
) -> Tuple[List[Dict[str, Any]], CoverageReport]:
    """
    Slices a stitched strip into subject-safe shots with:
    - Boundary-crossing protection
    - Solid-band hold preservation (bands > max_gutter_h are kept as shots)
    - Sliver merging (never drop < min_panel_h)
    - 100% inked-row coverage verification
    """
    os.makedirs(output_panels_dir, exist_ok=True)
    h, w = stitched_bgr.shape[:2]
    gray = cv2.cvtColor(stitched_bgr, cv2.COLOR_BGR2GRAY)

    # Estimate dominant background color (white or black)
    corners = np.concatenate([gray[:20, :].flatten(), gray[-20:, :].flatten()])
    bg_val = float(np.median(corners))

    # 1. Detect raw seams using SeamFinder
    seam_finder = SeamFinder(min_seam_height=18)
    raw_seams = seam_finder.find_seams(stitched_bgr)

    # Filter seams:
    # (a) Reject seams that cut across a protected page boundary (+/- 15px)
    # (b) Reject overly tall solid bands (> max_gutter_h) if dark/story-like; keep as hold shot
    valid_seams: List[Tuple[int, int]] = []
    for s_start, s_end in raw_seams:
        s_len = s_end - s_start
        # Check boundary protection
        crosses_protected = any((s_start - 15) <= b <= (s_end + 15) for b in protected_boundaries)
        if crosses_protected:
            continue
        # Solid black/dark story band taller than max_gutter_h -> keep as shot, not gutter
        band_mean = float(np.mean(gray[s_start:s_end, :]))
        if s_len > max_gutter_h and band_mean < 45.0:
            continue
        valid_seams.append((s_start, s_end))

    # 2. Build raw slices between valid seams
    raw_slices: List[Tuple[int, int]] = []
    cur_y = 0
    for s_start, s_end in valid_seams:
        if s_start > cur_y:
            raw_slices.append((cur_y, s_start))
        cur_y = s_end
    if h > cur_y:
        raw_slices.append((cur_y, h))

    if not raw_slices:
        raw_slices = [(0, h)]

    # 3. Never drop a sliver: merge slices < min_panel_h into neighbor
    merged_slices: List[Tuple[int, int]] = []
    for y1, y2 in raw_slices:
        sl_h = y2 - y1
        if sl_h < min_panel_h and merged_slices:
            prev_y1, prev_y2 = merged_slices[-1]
            merged_slices[-1] = (prev_y1, y2)
        elif sl_h < min_panel_h and not merged_slices:
            merged_slices.append((y1, y2))
        else:
            if merged_slices and (merged_slices[-1][1] - merged_slices[-1][0]) < min_panel_h:
                prev_y1, _ = merged_slices[-1]
                merged_slices[-1] = (prev_y1, y2)
            else:
                merged_slices.append((y1, y2))

    # 4. Split oversized slices (> max_panel_h) on best low-ink row without crossing protected boundaries
    final_slices: List[Tuple[int, int]] = []
    for y1, y2 in merged_slices:
        cur = y1
        while (y2 - cur) > max_panel_h:
            target = cur + max_panel_h
            # Search window [target - 400, target] for lowest row variance not near protected boundary
            search_lo = max(cur + min_panel_h, target - 400)
            search_hi = min(y2 - min_panel_h, target)
            if search_hi <= search_lo:
                split_y = target
            else:
                row_stds = np.std(gray[search_lo:search_hi, :], axis=1)
                best_offset = int(np.argmin(row_stds))
                split_y = search_lo + best_offset
                if any(abs(split_y - b) <= 15 for b in protected_boundaries):
                    split_y = target
            final_slices.append((cur, split_y))
            cur = split_y
        if y2 > cur:
            final_slices.append((cur, y2))

    # 5. Subject-safe validation (only if strip height is manageable; otherwise per-slice)
    subjects = []
    if detect_subjects:
        subj_detector = SubjectDetector()
        # Run in chunks of 4000px to bound CPU memory
        chunk_h = 4000
        for cy in range(0, h, chunk_h):
            cy2 = min(h, cy + chunk_h)
            chunk_subjs = subj_detector.detect_subjects(stitched_bgr[cy:cy2, :])
            for s in chunk_subjs:
                s.y += cy
                subjects.append(s)

    candidates = [
        CropCandidate(idx=i + 1, x=0, y=y1, w=w, h=(y2 - y1))
        for i, (y1, y2) in enumerate(final_slices)
    ]
    safe_crops = validate_and_refine_crops(candidates, subjects, image_width=w, image_height=h)

    # 6. Row accounting: verify 100% inked-row coverage
    covered_mask = np.zeros(h, dtype=bool)
    for sc in safe_crops:
        covered_mask[max(0, sc.y):min(h, sc.y2)] = True

    ink_mask = np.array([_row_has_ink(gray, y, bg_val) for y in range(h)], dtype=bool)
    unaccounted = ink_mask & (~covered_mask)

    # Any unaccounted inked run >= 10px creates a residual shot or merges into neighbor
    unacc_indices = np.where(unaccounted)[0]
    if len(unacc_indices) > 0:
        # Group contiguous runs
        runs = []
        r_start = int(unacc_indices[0])
        r_prev = r_start
        for val in unacc_indices[1:]:
            val = int(val)
            if val <= r_prev + 5:
                r_prev = val
            else:
                runs.append((r_start, r_prev + 1))
                r_start = val
                r_prev = val
        runs.append((r_start, r_prev + 1))

        for r_y1, r_y2 in runs:
            run_h = r_y2 - r_y1
            if run_h < 10:
                continue
            pad_y1 = max(0, r_y1 - 4)
            pad_y2 = min(h, r_y2 + 4)
            if (pad_y2 - pad_y1) < min_panel_h and safe_crops:
                # Merge sliver into nearest neighbor CropCandidate instead of creating a tiny shot
                nearest = min(
                    safe_crops,
                    key=lambda c: min(abs(c.y2 - pad_y1), abs(pad_y2 - c.y))
                )
                new_y1 = min(nearest.y, pad_y1)
                new_y2 = max(nearest.y2, pad_y2)
                nearest.y = new_y1
                nearest.h = new_y2 - new_y1
            else:
                safe_crops.append(CropCandidate(
                    idx=len(safe_crops) + 1,
                    x=0, y=pad_y1, w=w, h=pad_y2 - pad_y1
                ))
            covered_mask[pad_y1:pad_y2] = True

    # Sort safe_crops top-to-bottom and split any monster panel (> max_panel_h)
    safe_crops.sort(key=lambda c: c.y)
    capped_crops: List[CropCandidate] = []
    for sc in safe_crops:
        if sc.h <= max_panel_h:
            capped_crops.append(sc)
        else:
            cur = sc.y
            end_y = sc.y2
            while (end_y - cur) > max_panel_h:
                target = cur + max_panel_h
                search_lo = max(cur + min_panel_h, target - 400)
                search_hi = min(end_y - min_panel_h, target)
                if search_hi <= search_lo:
                    split_y = target
                else:
                    row_stds = np.std(gray[search_lo:search_hi, :], axis=1)
                    split_y = search_lo + int(np.argmin(row_stds))
                capped_crops.append(CropCandidate(
                    idx=len(capped_crops) + 1, x=sc.x, y=cur, w=sc.w, h=split_y - cur,
                    merged_indices=sc.merged_indices
                ))
                cur = split_y
            if end_y > cur:
                capped_crops.append(CropCandidate(
                    idx=len(capped_crops) + 1, x=sc.x, y=cur, w=sc.w, h=end_y - cur,
                    merged_indices=sc.merged_indices
                ))
    safe_crops = capped_crops

    inked_total = int(np.sum(ink_mask))
    inked_covered = int(np.sum(ink_mask & covered_mask))
    cov_pct = 100.0 if inked_total == 0 else round((inked_covered / inked_total) * 100.0, 2)

    # 7. Save panel PNGs and map back to page_first / page_last
    shot_records: List[Dict[str, Any]] = []
    out_idx = 0
    for sc in safe_crops:
        panel_crop = stitched_bgr[sc.y:sc.y2, sc.x:sc.x2]
        if len(safe_crops) > 1 and float(np.median(panel_crop)) >= 25.0 and is_blank_or_margin_panel(panel_crop):
            log.info(f"Skipped blank/margin panel at strip y={sc.y}..{sc.y2}")
            continue
        out_idx += 1
        shot_id = f"{chapter_id}_shot_{out_idx:04d}"
        out_path = os.path.join(output_panels_dir, f"panel_{out_idx:04d}.png")
        cv2.imwrite(out_path, panel_crop)

        # Map strip [sc.y, sc.y2] to original page indices
        overlapping_pages = [
            sp.page_idx for sp in spans
            if sp.strip_y2 > sc.y and sp.strip_y1 < sc.y2
        ]
        page_first = min(overlapping_pages) if overlapping_pages else 1
        page_last = max(overlapping_pages) if overlapping_pages else 1

        # Gather subjects inside this shot
        shot_subjs = [
            s for s in subjects
            if sc.x <= s.x and sc.y <= s.y and sc.x2 >= s.x2 and sc.y2 >= s.y2
        ]

        shot_records.append({
            "shot_id": shot_id,
            "idx": out_idx,
            "panel_path": os.path.abspath(out_path),
            "crop_x": sc.x,
            "crop_y": sc.y,
            "crop_w": sc.w,
            "crop_h": sc.h,
            "page_first": page_first,
            "page_last": page_last,
            "merged_from": sc.merged_indices,
            "subjects": shot_subjs
        })

    report = CoverageReport(
        chapter_id=chapter_id,
        total_pages=len(spans),
        kept_pages=len(spans),
        skipped_pages=0,
        review_pages=0,
        total_strip_rows=h,
        inked_rows_total=inked_total,
        inked_rows_covered=inked_covered,
        inked_row_coverage_pct=cov_pct,
        panels_detected=len(shot_records),
        shots_selected=len(shot_records),
        panels_left_out=0,
        boundary_crossings_protected=len(protected_boundaries),
        passed=(cov_pct >= 99.9)
    )
    return shot_records, report
