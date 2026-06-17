"""Lightweight focal-point estimation using image gradient saliency.

Replaces the expensive per-panel NVIDIA VLM API call for Ken-Burns zoom
centering.  Runs on CPU in ~5 ms per panel with no network dependency.
"""
from __future__ import annotations

import numpy as np
from PIL import Image


def estimate_focal_point(image_path):
    """Return (x_pct, y_pct) in 0-1 range using gradient-magnitude saliency.

    Falls back to (0.5, 0.5) if the image can't be read or has no edges.
    """
    try:
        img = Image.open(image_path).convert("L")
        arr = np.array(img, dtype=np.float32)
        gy, gx = np.gradient(arr)
        saliency = np.hypot(gx, gy)
        threshold = saliency.mean() + saliency.std()
        ys, xs = np.where(saliency > threshold)
        if xs.size == 0:
            return 0.5, 0.5
        # Bias the Y-axis focal point towards the top (20th percentile) to keep character heads in frame
        y_focal = float(np.percentile(ys, 20)) / arr.shape[0]
        x_focal = float(xs.mean()) / arr.shape[1]
        return x_focal, y_focal
    except Exception:
        return 0.5, 0.5
