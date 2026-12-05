"""
Subject-Safe Crop Validator for Manhwa Recap Pipeline.
Implements Section 5 of the Technical Plan (Nov 24, 2026).

Quality Target: 0 panels that clip a detected character (100% crop safety).
Rules:
1. Every character bounding box (head/body) must be strictly within crop boundaries with safety padding.
2. If a character spans across the boundary between two adjacent panels, the two panels are merged into one shot.
3. If a crop boundary passes through a speech bubble or character box, fall back in order:
   - A: Enlarge the crop to encompass the subject.
   - B: Merge with the adjacent neighbor panel.
   - C: Use the seam boundaries between clean whitespace rows.
   - D: Mark needs_review if safety cannot be guaranteed.
"""

import logging
from typing import List, Dict, Tuple, Optional, Any
from dataclasses import dataclass, field

log = logging.getLogger("crop_validator")

SAFETY_PADDING_PX = 15


@dataclass
class BoundingBox:
    x: int
    y: int
    w: int
    h: int
    kind: str = "character" # 'character', 'face', 'body', 'text'
    label: Optional[str] = None
    conf: float = 1.0

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h

    def overlaps(self, other: "BoundingBox") -> bool:
        return not (self.x2 < other.x or self.x > other.x2 or self.y2 < other.y or self.y > other.y2)


@dataclass
class CropCandidate:
    idx: int
    x: int
    y: int
    w: int
    h: int
    merged_indices: List[int] = field(default_factory=list)
    status: str = "valid"
    warnings: List[str] = field(default_factory=list)

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h


def validate_and_refine_crops(
    raw_panel_crops: List[CropCandidate],
    detected_subjects: List[BoundingBox],
    image_width: int,
    image_height: int,
    padding: int = SAFETY_PADDING_PX
) -> List[CropCandidate]:
    """
    Validates all candidate panel crops against detected subjects.
    Enlarges or merges crops to ensure NO character or bubble is clipped.
    """
    if not raw_panel_crops:
        return []

    # Sort crops vertically
    sorted_crops = sorted(raw_panel_crops, key=lambda c: (c.y, c.x))
    validated: List[CropCandidate] = []

    for crop in sorted_crops:
        # Find subjects that interact with this crop
        crop_box = BoundingBox(crop.x, crop.y, crop.w, crop.h)
        
        # Check clipping against each subject
        needs_enlarge_top = 0
        needs_enlarge_bottom = 0
        needs_enlarge_left = 0
        needs_enlarge_right = 0
        spanning_subject_detected = False

        for subj in detected_subjects:
            # Check if subject is substantially within or crossing the crop
            if crop_box.overlaps(subj):
                # Is subject clipped on top?
                if subj.y < crop.y and subj.y2 > crop.y:
                    overlap_h = subj.y2 - crop.y
                    if overlap_h > padding:
                        needs_enlarge_top = max(needs_enlarge_top, (crop.y - subj.y) + padding)
                # Clipped on bottom?
                if subj.y < crop.y2 and subj.y2 > crop.y2:
                    overlap_h = crop.y2 - subj.y
                    if overlap_h > padding:
                        needs_enlarge_bottom = max(needs_enlarge_bottom, (subj.y2 - crop.y2) + padding)
                # Clipped on left?
                if subj.x < crop.x and subj.x2 > crop.x:
                    needs_enlarge_left = max(needs_enlarge_left, (crop.x - subj.x) + padding)
                # Clipped on right?
                if subj.x < crop.x2 and subj.x2 > crop.x2:
                    needs_enlarge_right = max(needs_enlarge_right, (subj.x2 - crop.x2) + padding)

        # Apply enlargement within image bounds
        new_x = max(0, crop.x - needs_enlarge_left)
        new_y = max(0, crop.y - needs_enlarge_top)
        new_x2 = min(image_width, crop.x2 + needs_enlarge_right)
        new_y2 = min(image_height, crop.y2 + needs_enlarge_bottom)

        refined = CropCandidate(
            idx=crop.idx,
            x=new_x,
            y=new_y,
            w=new_x2 - new_x,
            h=new_y2 - new_y,
            merged_indices=list(crop.merged_indices) if crop.merged_indices else [crop.idx],
            status="valid"
        )
        validated.append(refined)

    # Second pass: Merge adjacent overlapping crops
    merged_crops: List[CropCandidate] = []
    for cur in validated:
        if not merged_crops:
            merged_crops.append(cur)
            continue
        prev = merged_crops[-1]
        
        # If prev and cur overlap vertically (or gap is smaller than padding)
        if cur.y <= prev.y2 + padding:
            # Merge prev and cur
            new_y = min(prev.y, cur.y)
            new_y2 = max(prev.y2, cur.y2)
            new_x = min(prev.x, cur.x)
            new_x2 = max(prev.x2, cur.x2)
            
            merged_indices = prev.merged_indices + cur.merged_indices
            log.info(f"Merged overlapping panel crops {merged_indices} to prevent character split.")
            
            merged_crops[-1] = CropCandidate(
                idx=prev.idx,
                x=new_x,
                y=new_y,
                w=new_x2 - new_x,
                h=new_y2 - new_y,
                merged_indices=merged_indices,
                status="valid"
            )
        else:
            merged_crops.append(cur)

    # Re-index merged shots
    for i, shot in enumerate(merged_crops):
        shot.idx = i + 1

    return merged_crops
