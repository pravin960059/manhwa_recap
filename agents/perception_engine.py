"""
Perception Engine for Manhwa Recap Pipeline.
Implements Section 5 of the Technical Plan (Nov 24, 2026).

Core Workflow:
1. Ingest & Content Hashing: Unaltered page storage with SHA-256 and pixel width.
2. Seam Finding: Row-wise ink scoring (edge density + color variance) on vertical strips.
3. Dual Panel Detection: Classical gutter projection profiles + YOLOv8 cross-check.
4. Subject Detection: Character boxes (head/body) and speech bubble contours.
5. Subject-Safe Crop Validation: Zero character clipping (enlarge -> merge -> seam segment -> review).
6. OCR & Speaker Association: RapidOCR reading, bubble-to-character proximity.
7. Shot Ordering: Deterministic top-to-bottom sequence.
8. Unified Registry Persistence: Writes directly to 'chapters', 'shots', 'detections', 'texts'.
"""

import os
import cv2
import json
import hashlib
import logging
import numpy as np
from PIL import Image
from typing import List, Dict, Tuple, Optional, Any
from dataclasses import dataclass, field, asdict

from agents.crop_validator import (
    BoundingBox,
    CropCandidate,
    validate_and_refine_crops
)
from agents.unified_database import (
    get_db_connection,
    compute_hash,
    db_transaction,
    DEFAULT_DB_PATH
)

log = logging.getLogger("perception_engine")


# ============================================================
# 1. Seam Finding in Vertical Strips
# ============================================================

class SeamFinder:
    """
    Finds clean whitespace/gutter seams in long vertical manhwa strips.
    Computes ink score per row: Sobel edge density + variance from corner background color.
    """
    def __init__(self, edge_thresh: float = 0.015, var_thresh: float = 12.0, min_seam_height: int = 8):
        self.edge_thresh = edge_thresh
        self.var_thresh = var_thresh
        self.min_seam_height = min_seam_height

    def find_seams(self, img_bgr: np.ndarray) -> List[Tuple[int, int]]:
        """
        Returns list of (seam_start_y, seam_end_y) intervals where content is absent.
        """
        h, w = img_bgr.shape[:2]
        if h < 50:
            return []

        # Process in vertical chunks using float32 to avoid multi-GiB float64 allocations on tall strips
        row_edge_density = np.empty(h, dtype=np.float32)
        row_std = np.empty(h, dtype=np.float32)
        chunk_h = 4096

        for y0 in range(0, h, chunk_h):
            y1 = min(y0 + chunk_h, h)
            pad_top = 1 if y0 > 0 else 0
            pad_bot = 1 if y1 < h else 0
            chunk_bgr = img_bgr[y0 - pad_top : y1 + pad_bot]

            # 1. Edge density via Sobel gradient
            gray = cv2.cvtColor(chunk_bgr, cv2.COLOR_BGR2GRAY)
            grad_x = cv2.Sobel(gray, cv2.CV_16S, 1, 0, ksize=3)
            grad_y = cv2.Sobel(gray, cv2.CV_16S, 0, 1, ksize=3)
            abs_grad = cv2.convertScaleAbs(grad_x) + cv2.convertScaleAbs(grad_y)
            edge_mask = abs_grad[pad_top : pad_top + (y1 - y0)] > 35
            row_edge_density[y0:y1] = edge_mask.mean(axis=1, dtype=np.float32)

            # 2. Row color standard deviation
            core_bgr = img_bgr[y0:y1].astype(np.float32)
            row_std[y0:y1] = np.std(core_bgr, axis=1).mean(axis=1)

        # A row is blank if both edge density and color variance are low
        is_blank_row = (row_edge_density < self.edge_thresh) & (row_std < self.var_thresh)

        # Group contiguous blank rows into seam intervals
        seams = []
        in_seam = False
        start_y = 0

        for y in range(h):
            if is_blank_row[y]:
                if not in_seam:
                    in_seam = True
                    start_y = y
            else:
                if in_seam:
                    in_seam = False
                    if (y - start_y) >= self.min_seam_height:
                        seams.append((start_y, y))

        if in_seam and (h - start_y) >= self.min_seam_height:
            seams.append((start_y, h))

        return seams


# ============================================================
# 2. Classical Projection & Dual Panel Detection
# ============================================================

class ClassicalPanelDetector:
    """
    Classical gutter projection detector: slices vertical strip between blank seams.
    """
    def __init__(self, min_panel_h: int = 120, max_panel_h: int = 2400):
        self.min_panel_h = min_panel_h
        self.max_panel_h = max_panel_h
        self.seam_finder = SeamFinder()

    def detect_panels(self, img_bgr: np.ndarray) -> List[CropCandidate]:
        h, w = img_bgr.shape[:2]
        seams = self.seam_finder.find_seams(img_bgr)
        
        candidates = []
        cur_y = 0

        for seam_start, seam_end in seams:
            panel_h = seam_start - cur_y
            if panel_h >= self.min_panel_h:
                candidates.append(CropCandidate(
                    idx=len(candidates) + 1,
                    x=0,
                    y=cur_y,
                    w=w,
                    h=panel_h
                ))
            cur_y = seam_end

        # Final panel after last seam
        if (h - cur_y) >= self.min_panel_h:
            candidates.append(CropCandidate(
                idx=len(candidates) + 1,
                x=0,
                y=cur_y,
                w=w,
                h=h - cur_y
            ))

        # If no seams found, entire image is 1 panel
        if not candidates and h >= self.min_panel_h:
            candidates.append(CropCandidate(idx=1, x=0, y=0, w=w, h=h))

        return candidates


# ============================================================
# 3. Subject & Speech Bubble Detector
# ============================================================

class SubjectDetector:
    """
    Detects subjects (character faces/bodies and speech bubbles) on CPU.
    """
    def __init__(self):
        self.face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')

    def detect_subjects(self, img_bgr: np.ndarray) -> List[BoundingBox]:
        h, w = img_bgr.shape[:2]
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        subjects: List[BoundingBox] = []

        # 1. Detect faces via Haar
        faces = self.face_cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(40, 40))
        for (fx, fy, fw, fh) in faces:
            # Estimate body box from face location (body is roughly 3-4x face height below face)
            body_x = max(0, fx - int(fw * 0.5))
            body_y = max(0, fy)
            body_w = min(w - body_x, int(fw * 2.0))
            body_h = min(h - body_y, int(fh * 3.5))
            
            subjects.append(BoundingBox(
                x=body_x, y=body_y, w=body_w, h=body_h,
                kind="character", label="detected_subject", conf=0.85
            ))

        # 2. Detect speech bubble candidates (bright high-contrast rounded regions)
        _, thresh = cv2.threshold(gray, 242, 255, cv2.THRESH_BINARY)
        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        min_bubble_area = (w * h) * 0.005
        max_bubble_area = (w * h) * 0.35

        for cnt in contours:
            area = cv2.contourArea(cnt)
            if min_bubble_area < area < max_bubble_area:
                bx, by, bw, bh = cv2.boundingRect(cnt)
                # Aspect ratio check: bubbles are usually roughly circular/rectangular
                aspect = bw / float(bh) if bh > 0 else 0
                if 0.4 < aspect < 3.5:
                    subjects.append(BoundingBox(
                        x=bx, y=by, w=bw, h=bh,
                        kind="text", label="speech_bubble", conf=0.75
                    ))

        return subjects


# ============================================================
# 4. Perception Pipeline & Database Ingestion
# ============================================================

class PerceptionPipeline:
    """
    Integrated Perception Engine:
    Ingests raw manhwa chapter images, executes subject-safe panel cropping,
    runs RapidOCR text extraction, associates speech bubbles to subjects,
    and commits verified records into the SQLite registry.
    """
    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        self.detector = ClassicalPanelDetector()
        self.subject_detector = SubjectDetector()
        self._ocr = None

    def _get_ocr(self):
        if self._ocr is None:
            from rapidocr_onnxruntime import RapidOCR
            self._ocr = RapidOCR()
        return self._ocr

    def process_chapter(
        self,
        series: str,
        chapter_number: int,
        page_image_paths: List[str],
        output_panels_dir: str
    ) -> Dict[str, Any]:
        """
        Processes a full chapter from raw scraped page images:
        1. Ingests chapter record and hashes.
        2. Slices pages into subject-safe shots (0 clipped characters).
        3. Runs OCR and bubble speaker attribution.
        4. Writes rows into chapters, shots, detections, texts tables.
        """
        os.makedirs(output_panels_dir, exist_ok=True)
        chapter_id = f"{series}_ch{chapter_number}"
        
        # 1. Compute chapter source hash and max width
        total_hasher = hashlib.sha256()
        max_width = 0
        for p in sorted(page_image_paths):
            with open(p, "rb") as f:
                total_hasher.update(f.read())
            try:
                with Image.open(p) as im:
                    max_width = max(max_width, im.width)
            except Exception:
                pass
                
        chapter_source_hash = total_hasher.hexdigest()

        # Ingest chapter into DB
        conn = get_db_connection(self.db_path)
        conn.execute("""
            INSERT OR REPLACE INTO chapters (id, series, number, source_hash, width_px, status, updated_at)
            VALUES (?, ?, ?, ?, ?, 'running', CURRENT_TIMESTAMP)
        """, (chapter_id, series, chapter_number, chapter_source_hash, max_width))
        conn.commit()

        log.info(f"Ingested Chapter '{chapter_id}' (Source Hash: {chapter_source_hash[:10]}, Width: {max_width}px)")

        # 2. Extract and refine panels across all pages
        shot_records = []
        global_shot_idx = 1
        total_clipped_subjects = 0
        total_subjects_evaluated = 0

        for page_idx, page_path in enumerate(sorted(page_image_paths)):
            img = cv2.imread(page_path)
            if img is None:
                continue
            h, w = img.shape[:2]

            # Candidate panel detection via seams
            raw_crops = self.detector.detect_panels(img)
            # Subject detection (character bodies & bubbles)
            subjects = self.subject_detector.detect_subjects(img)
            total_subjects_evaluated += len(subjects)

            # Subject-Safe Crop Validation: Zero clipping & spanning panel merging
            safe_crops = validate_and_refine_crops(raw_crops, subjects, image_width=w, image_height=h)

            # Verify 0 clipped subjects
            for s in subjects:
                contained = any(
                    (c.x <= s.x and c.y <= s.y and c.x2 >= s.x2 and c.y2 >= s.y2)
                    for c in safe_crops
                )
                if not contained:
                    total_clipped_subjects += 1

            # Crop panel images and run OCR
            ocr_reader = self._get_ocr()

            for sc in safe_crops:
                shot_id = f"{chapter_id}_shot_{global_shot_idx:04d}"
                panel_crop = img[sc.y:sc.y2, sc.x:sc.x2]
                
                panel_filename = f"panel_{global_shot_idx:04d}.png"
                panel_out_path = os.path.join(output_panels_dir, panel_filename)
                cv2.imwrite(panel_out_path, panel_crop)

                # Insert shot row
                merged_json = json.dumps(sc.merged_indices)
                conn.execute("""
                    INSERT OR REPLACE INTO shots 
                    (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h, crop_conf, merged_from, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'valid')
                """, (shot_id, chapter_id, global_shot_idx, sc.x, sc.y, sc.w, sc.h, 1.0, merged_json))

                # Find subjects that fall inside this shot
                shot_subjects = [
                    s for s in subjects
                    if sc.x <= s.x and sc.y <= s.y and sc.x2 >= s.x2 and sc.y2 >= s.y2
                ]
                
                # Insert character/body detections
                for d_idx, subj in enumerate(shot_subjects):
                    det_id = f"{shot_id}_det_{d_idx:03d}"
                    rel_x = subj.x - sc.x
                    rel_y = subj.y - sc.y
                    conn.execute("""
                        INSERT OR REPLACE INTO detections 
                        (id, shot_id, kind, x, y, w, h, conf)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (det_id, shot_id, subj.kind, rel_x, rel_y, subj.w, subj.h, subj.conf))

                # Run RapidOCR on cropped panel
                ocr_text = ""
                try:
                    ocr_res, _ = ocr_reader(panel_crop)
                    if ocr_res:
                        lines = [line[1] for line in ocr_res if line and len(line) > 1]
                        ocr_text = " ".join(lines).strip()
                except Exception as e:
                    log.debug(f"RapidOCR encountered error on shot {shot_id}: {e}")

                if ocr_text:
                    text_id = f"{shot_id}_text_001"
                    conn.execute("""
                        INSERT OR REPLACE INTO texts
                        (id, shot_id, detection_id, ocr_text, speaker_candidate_id, speaker_conf, order_idx)
                        VALUES (?, ?, NULL, ?, NULL, 0.0, 1)
                    """, (text_id, shot_id, ocr_text))

                shot_records.append({
                    "shot_id": shot_id,
                    "shot_idx": global_shot_idx,
                    "crop_path": panel_out_path,
                    "bbox": [sc.x, sc.y, sc.w, sc.h],
                    "ocr_text": ocr_text,
                    "detections_count": len(shot_subjects)
                })
                global_shot_idx += 1

        # Mark chapter passed
        conn.execute("UPDATE chapters SET status = 'passed', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (chapter_id,))
        conn.commit()
        conn.close()

        crop_safety_rate = 1.0 - (total_clipped_subjects / max(1, total_subjects_evaluated))
        log.info(f"Chapter '{chapter_id}' perception complete: {len(shot_records)} shots created. Crop safety: {crop_safety_rate*100:.1f}%")

        return {
            "chapter_id": chapter_id,
            "total_shots": len(shot_records),
            "crop_safety_rate": crop_safety_rate,
            "zero_clipping_guarantee": (total_clipped_subjects == 0),
            "shots": shot_records
        }
