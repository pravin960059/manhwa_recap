"""
PANEL CROPPER UTILITY
- Auto-detects panel boundaries in vertical manhwa strips by analyzing pixel rows.
- Detects split panels (adjacent panels that form a continuous image) and merges them.
- Trims whitespace/gutters from panels.
- Normalizes panel sizes for consistent output.
"""

import os
import json
import glob
import math
from PIL import Image
import cv2
import numpy as np


# Constants for panel detection
MIN_PANEL_HEIGHT = 250  # Increased to filter small panels
MIN_PANEL_WIDTH = 300   # Increased to avoid thin fragments
MIN_PANEL_AREA = 75000  # Increased to reduce panel count
MIN_GUTTER = 4          # Consecutive background rows to split panels
BG_RATIO_THRESH = 0.985 # Background threshold for row detection
THRESHOLD = 30          # Pixel difference threshold for content detection
TRIM_MARGIN = 35        # Safety margin around content to prevent clipping heads/feet
TRIM_THRESHOLD = 25     # Pixel diff for trim content detection
TRIM_BG_RATIO = 0.95    # Background ratio for trim


def _detect_bg_color(img):
    """Detect background color from image corners and edges."""
    w, h = img.size
    corners = [
        img.getpixel((0, 0)),
        img.getpixel((w - 1, 0)),
        img.getpixel((0, h - 1)),
        img.getpixel((w - 1, h - 1)),
    ]
    edges = [
        img.getpixel((w // 2, 0)),
        img.getpixel((w // 2, h - 1)),
        img.getpixel((0, h // 2)),
        img.getpixel((w - 1, h // 2)),
    ]
    all_samples = corners + edges
    return max(set(all_samples), key=all_samples.count)


def trim_whitespace(img_path_or_img, margin=TRIM_MARGIN, threshold=TRIM_THRESHOLD, bg_ratio=TRIM_BG_RATIO):
    """
    High-performance NumPy vectorized whitespace trimmer with safety padding.
    Prevents head/body clipping while operating ~100x faster than pure Python pixel loops.
    """
    if isinstance(img_path_or_img, str):
        img = Image.open(img_path_or_img).convert("RGB")
    else:
        img = img_path_or_img.convert("RGB")

    w, h = img.size
    if w < MIN_PANEL_WIDTH or h < MIN_PANEL_HEIGHT:
        return img

    bg_color = np.array(_detect_bg_color(img), dtype=int)
    arr = np.array(img, dtype=int)  # Shape (H, W, 3)

    # Vectorized background difference mask
    diff = np.abs(arr - bg_color).sum(axis=2)  # Shape (H, W)
    content_mask = diff > threshold

    # Find content bounds row-wise and column-wise
    row_ratios = content_mask.mean(axis=1)
    col_ratios = content_mask.mean(axis=0)

    content_rows = np.where(row_ratios > (1.0 - bg_ratio))[0]
    content_cols = np.where(col_ratios > (1.0 - bg_ratio))[0]

    if len(content_rows) == 0 or len(content_cols) == 0:
        return img

    top = max(0, content_rows[0] - margin)
    bottom = min(h, content_rows[-1] + margin)
    left = max(0, content_cols[0] - margin)
    right = min(w, content_cols[-1] + margin)

    return img.crop((left, top, right, bottom))


def edge_similarity(img1, img2):
    """
    Vectorized comparison between the bottom edge of img1 and top edge of img2.
    Returns a similarity score 0.0-1.0 (1.0 = identical).
    """
    w1, h1 = img1.size
    w2, h2 = img2.size
    strip_height = min(12, h1 // 4, h2 // 4)
    if strip_height < 2:
        return 0.0

    try:
        arr1 = np.array(img1.crop((0, h1 - strip_height, w1, h1)).resize((128, strip_height)), dtype=float)
        arr2 = np.array(img2.crop((0, 0, w2, strip_height)).resize((128, strip_height)), dtype=float)

        diff = np.mean(np.abs(arr1 - arr2))
        return max(0.0, min(1.0, 1.0 - (diff / 200.0)))
    except Exception:
        return 0.0


def detect_split_panels(panel_paths, similarity_threshold=0.85):
    """
    Detect which adjacent panels should be merged because they form a continuous image.
    Returns a list of merge groups: [(start_idx, end_idx), ...]
    where end_idx is inclusive.
    """
    if len(panel_paths) < 2:
        return []

    images = []
    for p in panel_paths:
        try:
            images.append(Image.open(p).convert("RGB"))
        except Exception:
            images.append(None)

    merge_groups = []
    i = 0
    while i < len(images) - 1:
        if images[i] is None or images[i + 1] is None:
            i += 1
            continue
        sim = edge_similarity(images[i], images[i + 1])
        if sim >= similarity_threshold:
            # Found a split — find the full chain
            start = i
            while i < len(images) - 1 and images[i] is not None and images[i + 1] is not None:
                sim = edge_similarity(images[i], images[i + 1])
                if sim < similarity_threshold:
                    break
                i += 1
            if i > start:
                merge_groups.append((start, i))
        i += 1

    for g in merge_groups:
        print(f"[PANEL CROPPER] Merge detected: panels {g[0]+1}-{g[1]+1} (edge sim: checking...)")

    return merge_groups


def merge_panels(panel_paths, start_idx, end_idx, output_dir, base_name="merged"):
    """
    Merge consecutive panels that form a continuous image.
    Stitches them vertically into one image.
    Returns the output file path.
    """
    images = []
    for i in range(start_idx, end_idx + 1):
        try:
            img = Image.open(panel_paths[i]).convert("RGB")
            images.append(img)
        except Exception as e:
            print(f"[PANEL CROPPER] Error loading panel {i + 1}: {e}")
            return None

    if not images:
        return None

    # Stitch vertically
    widths = [im.width for im in images]
    max_width = max(widths)
    total_height = sum(im.height for im in images)

    stitched = Image.new("RGB", (max_width, total_height), (255, 255, 255))
    y_offset = 0
    for im in images:
        x_offset = (max_width - im.width) // 2
        stitched.paste(im, (x_offset, y_offset))
        y_offset += im.height

    out_path = os.path.join(output_dir, f"{base_name}.png")
    stitched.save(out_path)
    print(f"[PANEL CROPPER] Merged {len(images)} panels -> {out_path} ({stitched.width}x{stitched.height})")
    return out_path


def find_best_cut_row(img, bg_color, target_y, window=200, threshold=20, protected_ranges=None):
    """
    High-performance NumPy vectorized search for gutter cut row.
    Prevents cutting through protected character contours or speech bubbles.
    """
    if protected_ranges is None:
        protected_ranges = []

    width, height = img.size
    y_min = max(0, target_y - window)
    y_max = min(height - 1, target_y + window)

    if y_max <= y_min:
        return target_y

    crop_img = img.crop((0, y_min, width, y_max + 1))
    arr = np.array(crop_img, dtype=int)  # Shape (window_h, width, 3)
    bg = np.array(bg_color, dtype=int)

    # Vectorized background ratio computation
    diff = np.abs(arr - bg).sum(axis=2)  # Shape (window_h, width)
    bg_mask = diff < threshold
    ratios = bg_mask.mean(axis=1)  # Shape (window_h,)

    # Apply protection penalty for character/bubble contours
    for i, y in enumerate(range(y_min, y_max + 1)):
        if any(py1 <= y <= py2 for py1, py2 in protected_ranges):
            ratios[i] = -1.0

    best_ratio = np.max(ratios)
    if best_ratio >= 0:
        best_indices = np.where(ratios == best_ratio)[0]
        middle_idx = best_indices[len(best_indices) // 2]
        return y_min + int(middle_idx)

    return target_y


def get_protected_y_ranges(img_pil):
    """
    Detects protected Y-ranges (heads, torsos, speech bubbles) using OpenCV contours.
    Merges ranges within 120px to prevent cutting character heads from bodies.
    """
    try:
        open_cv_image = np.array(img_pil)
        gray = cv2.cvtColor(open_cv_image, cv2.COLOR_RGB2GRAY)

        adaptive = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                          cv2.THRESH_BINARY_INV, 21, 10)
        edges = cv2.Canny(gray, 50, 150)
        edges_dilated = cv2.dilate(edges, np.ones((5, 5), np.uint8), iterations=2)

        combined = cv2.bitwise_or(adaptive, edges_dilated)
        contours, _ = cv2.findContours(combined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        protected = []
        for cnt in contours:
            x, y, w, h = cv2.boundingRect(cnt)
            if w > 30 and h > 40:
                protected.append((y, y + h))

        # Merge ranges within 120px to keep head, neck, torso, and legs connected
        if protected:
            protected.sort()
            merged = [protected[0]]
            for start, end in protected[1:]:
                prev_start, prev_end = merged[-1]
                if start - prev_end < 120:
                    merged[-1] = (prev_start, max(prev_end, end))
                else:
                    merged.append((start, end))
            protected = merged

        return protected
    except Exception:
        return []

def split_tall_image_smart(img, bg_color, y_start, y_end, output_dir, start_index=1):
    """
    Smartly split a tall image section into smaller panels (<= 1200px height)
    using content-aware cut row detection.
    """
    width = img.width
    current_y = y_start
    cropped_paths = []
    panel_index = start_index

    # Detect all speech bubbles and character boundaries in the entire segment
    segment_img = img.crop((0, y_start, width, y_end))
    protected_local = get_protected_y_ranges(segment_img)
    protected_global = [(y1 + y_start, y2 + y_start) for y1, y2 in protected_local]

    overlap_px = 40

    while (y_end - current_y) > 2000:
        remaining_h = y_end - current_y
        remaining_splits = math.ceil(remaining_h / 1000)
        target_step = remaining_h // remaining_splits

        target_y = current_y + target_step
        window_size = min(600, target_step // 2)
        cut_y = find_best_cut_row(img, bg_color, target_y, window=window_size, protected_ranges=protected_global)

        if cut_y <= current_y:
            cut_y = current_y + target_step

        # Add overlap so partial characters appear in at least one full panel
        crop_end = min(cut_y + overlap_px, y_end)
        cropped = img.crop((0, current_y, width, crop_end))
        cropped = trim_whitespace(cropped)
        out_path = os.path.join(output_dir, f"panel_{str(panel_index).zfill(3)}.png")
        cropped.save(out_path)
        cropped_paths.append(out_path)

        panel_index += 1
        current_y = cut_y

    # Crop the remaining part
    if (y_end - current_y) > 0:
        cropped = img.crop((0, current_y, width, y_end))
        cropped = trim_whitespace(cropped)
        out_path = os.path.join(output_dir, f"panel_{str(panel_index).zfill(3)}.png")
        cropped.save(out_path)
        cropped_paths.append(out_path)

    return cropped_paths


def crop_panels(image_path, output_dir, start_index=1, enable_merge=True):
    """
    Loads a vertical manhwa strip, detects panels by finding horizontal white-space rows,
    crops out the individual panels, trims whitespace, and saves them.
    Returns the list of cropped panel file paths.
    """
    print(f"[PANEL CROPPER] Processing {image_path}...")

    try:
        img = Image.open(image_path).convert("RGB")
    except Exception as e:
        print(f"[PANEL CROPPER] Error opening image {image_path}: {e}")
        return []

    width, height = img.size
    bg_color = _detect_bg_color(img)

    # Analyze row by row for panel detection
    is_row_bg = []
    threshold = THRESHOLD
    bg_ratio_thresh = BG_RATIO_THRESH

    for y in range(height):
        bg_pixels = 0
        step = max(1, width // 200)
        samples = 0
        for x in range(0, width, step):
            pixel = img.getpixel((x, y))
            diff = sum(abs(pixel[c] - bg_color[c]) for c in range(3))
            if diff < threshold:
                bg_pixels += 1
            samples += 1
        ratio = bg_pixels / samples if samples > 0 else 1.0
        is_row_bg.append(ratio >= bg_ratio_thresh)

    # Group non-bg rows into contiguous panel blocks
    # Require MIN_GUTTER consecutive bg rows to trigger a panel boundary
    panels = []
    in_panel = False
    start_y = 0
    consecutive_bg = 0

    for y in range(height):
        is_bg = is_row_bg[y]

        if not is_bg:
            if not in_panel:
                in_panel = True
                start_y = y
            consecutive_bg = 0
        else:
            if in_panel:
                consecutive_bg += 1
                if consecutive_bg >= MIN_GUTTER:
                    end_y = y - MIN_GUTTER + 1
                    h = end_y - start_y
                    if h >= MIN_PANEL_HEIGHT:
                        panels.append((start_y, end_y))
                    in_panel = False
                    consecutive_bg = 0

    if in_panel:
        end_y = height
        if end_y - start_y >= MIN_PANEL_HEIGHT:
            panels.append((start_y, end_y))

    os.makedirs(output_dir, exist_ok=True)
    cropped_paths = []
    panel_index = start_index

    # No panels detected — split tall image
    if not panels:
        print("[PANEL CROPPER] No distinct whitespace gaps detected. Splitting tall image.")
        if height > 2000:
            paths = split_tall_image_smart(img, bg_color, 0, height, output_dir, start_index=panel_index)
            cropped_paths.extend(paths)
        else:
            out_path = os.path.join(output_dir, f"panel_{str(panel_index).zfill(3)}.png")
            img.save(out_path)
            cropped_paths.append(out_path)
        return cropped_paths

    # Crop each panel with whitespace trimming
    for start_y, end_y in panels:
        margin = TRIM_MARGIN
        y0 = max(0, start_y - margin)
        y1 = min(height, end_y + margin)
        panel_h = y1 - y0

        if panel_h > 2000:
            paths = split_tall_image_smart(img, bg_color, y0, y1, output_dir, start_index=panel_index)
            cropped_paths.extend(paths)
            panel_index += len(paths)
        else:
            cropped = img.crop((0, y0, width, y1))
            cropped = trim_whitespace(cropped)
            # Filter out noise: check minimum dimensions and area
            if cropped.width >= MIN_PANEL_WIDTH and cropped.height >= MIN_PANEL_HEIGHT:
                if cropped.width * cropped.height >= MIN_PANEL_AREA:
                    out_path = os.path.join(output_dir, f"panel_{str(panel_index).zfill(3)}.png")
                    cropped.save(out_path)
                    cropped_paths.append(out_path)
                    panel_index += 1
                else:
                    print(f"[PANEL CROPPER] Skipping small panel {panel_index}: {cropped.width}x{cropped.height} (area < {MIN_PANEL_AREA})")
            else:
                print(f"[PANEL CROPPER] Skipping thin panel {panel_index}: {cropped.width}x{cropped.height}")

    return cropped_paths


def post_process_panels(panel_dir, output_dir=None):
    """
    Post-process already-cropped panels:
    1. Detect split-panel merges
    2. Trim whitespace
    3. Generate panel_metadata.json
    Returns (merged_paths, metadata).
    """
    if output_dir is None:
        output_dir = panel_dir

    panel_paths = sorted(glob.glob(os.path.join(panel_dir, "panel_*.png")))
    if not panel_paths:
        print("[PANEL CROPPER] No panels found for post-processing.")
        return [], []

    print(f"[PANEL CROPPER] Post-processing {len(panel_paths)} panels...")

    # Step 1: Trim whitespace on all panels
    trimmed_paths = []
    for i, p in enumerate(panel_paths):
        trimmed = trim_whitespace(p)
        out = os.path.join(output_dir, f"panel_{str(i + 1).zfill(3)}.png")
        trimmed.save(out)
        trimmed_paths.append(out)

    # Step 2: Detect split-panel merges
    merge_groups = detect_split_panels(trimmed_paths)
    if merge_groups:
        print(f"[PANEL CROPPER] Found {len(merge_groups)} split-panel merge groups")
        merged_paths = []
        merge_offset = 0
        for start, end in merge_groups:
            # Add panels before merge group
            while merge_offset < start:
                merged_paths.append(trimmed_paths[merge_offset])
                merge_offset += 1
            # Merge the group
            merged = merge_panels(trimmed_paths, start, end, output_dir,
                                  base_name=f"panel_{str(len(merged_paths) + 1).zfill(3)}")
            if merged:
                merged_paths.append(merged)
            merge_offset = end + 1
        # Add remaining panels
        while merge_offset < len(trimmed_paths):
            merged_paths.append(trimmed_paths[merge_offset])
            merge_offset += 1

        # Rename sequentially
        for i, p in enumerate(merged_paths):
            new_name = os.path.join(output_dir, f"panel_{str(i + 1).zfill(3)}.png")
            if p != new_name:
                os.rename(p, new_name)
        panel_paths = sorted(glob.glob(os.path.join(output_dir, "panel_*.png")))
    else:
        panel_paths = trimmed_paths
        print("[PANEL CROPPER] No split-panel merges detected.")

    # Step 3: Filter out small noise panels (area < MIN_PANEL_AREA)
    filtered_paths = []
    for p in panel_paths:
        try:
            im = Image.open(p)
            if im.width * im.height >= MIN_PANEL_AREA and im.width >= MIN_PANEL_WIDTH and im.height >= MIN_PANEL_HEIGHT:
                filtered_paths.append(p)
            else:
                print(f"[PANEL CROPPER] Filtering out noise panel: {p} ({im.width}x{im.height})")
            im.close()
        except Exception:
            filtered_paths.append(p)
    panel_paths = filtered_paths

    # Step 4: Build metadata
    metadata = []
    for i, p in enumerate(panel_paths):
        try:
            im = Image.open(p)
            metadata.append({
                "id": i + 1,
                "filename": os.path.basename(p),
                "width": im.width,
                "height": im.height,
                "included": True,
            })
            im.close()
        except Exception:
            metadata.append({
                "id": i + 1,
                "filename": os.path.basename(p),
                "included": True,
            })

    print(f"[PANEL CROPPER] Post-processing complete: {len(panel_paths)} panels, {len(merge_groups)} merges")
    return panel_paths, metadata


def force_make_panels_same(panels_dir: str, pid1: int = 102, pid2: int = 103, mode: str = "stitch") -> bool:
    """
    Force panel pid1 and pid2 to be identical or merged together.
    - If mode == "copy": Copies panel_pid1 to panel_pid2 so both use the exact same image.
    - If mode == "stitch": Vertically stitches panel_pid1 and panel_pid2 into one image,
      and sets both panel_pid1 and panel_pid2 to the stitched image.
    """
    import shutil
    from PIL import Image

    path1 = None
    path2 = None
    if os.path.exists(panels_dir):
        for f in os.listdir(panels_dir):
            if f"panel_{pid1:04d}" in f or f"panel_{pid1:03d}" in f or f"panel_{pid1}." in f:
                path1 = os.path.join(panels_dir, f)
            if f"panel_{pid2:04d}" in f or f"panel_{pid2:03d}" in f or f"panel_{pid2}." in f:
                path2 = os.path.join(panels_dir, f)

    if not path1:
        print(f"[PANEL CROPPER] Panel {pid1} not found in {panels_dir}")
        return False

    if mode == "copy" or not path2:
        out_p2 = os.path.join(panels_dir, f"panel_{pid2:04d}.png")
        shutil.copyfile(path1, out_p2)
        print(f"[PANEL CROPPER] Made panel {pid2} identical to panel {pid1} (copied -> {out_p2})")
        return True

    if mode == "stitch":
        try:
            img1 = Image.open(path1).convert("RGB")
            img2 = Image.open(path2).convert("RGB")
            max_w = max(img1.width, img2.width)
            total_h = img1.height + img2.height
            stitched = Image.new("RGB", (max_w, total_h), (255, 255, 255))
            stitched.paste(img1, ((max_w - img1.width) // 2, 0))
            stitched.paste(img2, ((max_w - img2.width) // 2, img1.height))

            stitched.save(path1)
            stitched.save(path2)
            print(f"[PANEL CROPPER] Stitched panels {pid1} & {pid2} into unified vertical image ({max_w}x{total_h})")
            return True
        except Exception as e:
            print(f"[PANEL CROPPER] Error stitching panels {pid1} and {pid2}: {e}")
            return False
    return False

