"""
Python Virtual Camera Engine for Manhwa Recap Pipeline.
Implements Section 9 of the Technical Plan (Nov 24, 2026).

Eliminates FFmpeg zoompan jitter defect entirely:
- Sub-pixel floating-point camera windows (start window -> end window)
- Smootherstep easing: e(tau) = 6*tau^5 - 15*tau^4 + 10*tau^3 (zero velocity & acceleration at boundaries)
- Log-space scale interpolation: s(t) = s_0 * (s_1 / s_0)^e(tau)
- OpenCV warpAffine per-frame resampling (Lanczos/Cubic for upscaling, Area for downscaling)
- Automatic smoothness test via discrete second difference: d^2(pos)/dt^2
- Direct piping of raw BGR frames to FFmpeg stdin for high-speed hardware or libx264 encoding
"""

import os
import math
import subprocess
import numpy as np
import cv2
import logging
from typing import Tuple, Dict, Any, Optional, List

log = logging.getLogger("virtual_camera")


def smootherstep(tau: float) -> float:
    """
    Smootherstep polynomial: e(tau) = 6*tau^5 - 15*tau^4 + 10*tau^3
    Has zero 1st and 2nd derivatives at tau=0 and tau=1, guaranteeing zero jerk.
    """
    tau = max(0.0, min(1.0, tau))
    return tau * tau * tau * (tau * (tau * 6.0 - 15.0) + 10.0)


def interpolate_camera_window(
    start_window: Tuple[float, float, float, float], # (x, y, w, h) in source pixels
    end_window: Tuple[float, float, float, float],
    tau: float
) -> Tuple[float, float, float, float]:
    """
    Compute camera window at normalized progress tau in [0, 1].
    Interpolates scale in log space and center in linear space using smootherstep.
    """
    e = smootherstep(tau)
    
    x0, y0, w0, h0 = start_window
    x1, y1, w1, h1 = end_window
    
    # Centers
    cx0, cy0 = x0 + w0 / 2.0, y0 + h0 / 2.0
    cx1, cy1 = x1 + w1 / 2.0, y1 + h1 / 2.0
    
    # Eased center
    cx = cx0 + (cx1 - cx0) * e
    cy = cy0 + (cy1 - cy0) * e
    
    # Log-space scale interpolation
    scale_factor = (w1 / w0) ** e if w0 > 0 else 1.0
    w = w0 * scale_factor
    h = h0 * scale_factor
    
    x = cx - w / 2.0
    y = cy - h / 2.0
    
    return (x, y, w, h)


def check_camera_smoothness(
    trajectory: List[Tuple[float, float, float, float]],
    fps: float = 30.0,
    max_accel_pos: float = 1200.0, # max px/s^2 acceleration
    max_accel_scale: float = 2.0
) -> Tuple[bool, float, float]:
    """
    Automatic smoothness test: Computes second difference across window trajectory.
    Returns: (is_smooth, peak_pos_accel, peak_scale_accel)
    """
    if len(trajectory) < 3:
        return True, 0.0, 0.0

    centers = np.array([[w[0] + w[2]/2.0, w[1] + w[3]/2.0] for w in trajectory])
    w0 = trajectory[0][2] if trajectory[0][2] > 0 else 1.0
    scales = np.array([w[2] / w0 for w in trajectory])
    
    dt = 1.0 / fps
    # Second difference for position
    vel = np.diff(centers, axis=0) / dt
    accel = np.diff(vel, axis=0) / dt
    pos_accel_mag = np.linalg.norm(accel, axis=1)
    peak_pos_accel = float(np.max(pos_accel_mag)) if len(pos_accel_mag) > 0 else 0.0
    
    # Second difference for scale
    scale_vel = np.diff(scales) / dt
    scale_accel = np.diff(scale_vel) / dt
    peak_scale_accel = float(np.max(np.abs(scale_accel))) if len(scale_accel) > 0 else 0.0
    
    is_smooth = (peak_pos_accel <= max_accel_pos) and (peak_scale_accel <= max_accel_scale)
    return is_smooth, peak_pos_accel, peak_scale_accel


def render_camera_frame(
    src_img: np.ndarray,
    window: Tuple[float, float, float, float],
    out_w: int = 1920,
    out_h: int = 1080
) -> np.ndarray:
    """
    Renders one frame from source image by applying sub-pixel affine transformation.
    Handles padding so window never reads outside boundary with black/blurred padding.
    """
    wx, wy, ww, wh = window
    src_h, src_w = src_img.shape[:2]
    
    # 3 points in source window
    src_pts = np.float32([
        [wx, wy],
        [wx + ww, wy],
        [wx, wy + wh]
    ])
    
    # 3 corresponding points in target output frame
    dst_pts = np.float32([
        [0.0, 0.0],
        [float(out_w), 0.0],
        [0.0, float(out_h)]
    ])
    
    M = cv2.getAffineTransform(src_pts, dst_pts)
    
    # Select interpolation filter
    scale_x = out_w / ww if ww > 0 else 1.0
    if scale_x > 1.05:
        # Enlarging
        interp = cv2.INTER_LANCZOS4
    elif scale_x < 0.95:
        # Shrinking
        interp = cv2.INTER_AREA
    else:
        interp = cv2.INTER_LINEAR
        
    out_frame = cv2.warpAffine(
        src_img,
        M,
        (out_w, out_h),
        flags=interp,
        borderMode=cv2.BORDER_REFLECT_101
    )
    return out_frame


def plan_camera_path(
    img_w: int,
    img_h: int,
    target_aspect: float = 16.0 / 9.0,
    is_tall: bool = False,
    focal_center: Optional[Tuple[float, float]] = None,
    zoom_ratio: float = 1.15,
    duration_s: float = 4.0
) -> Tuple[Tuple[float, float, float, float], Tuple[float, float, float, float]]:
    """
    Camera Planner (Director):
    Chooses start_window and end_window based on panel geometry:
    - Tall webtoon panels: smooth vertical pan from top to bottom (capped by max speed)
    - Standard panels: gentle zoom push-in or pull-out centered near focal point
    """
    # Desired window size maintaining target aspect ratio
    if img_w / img_h > target_aspect:
        # Width constrained
        h = float(img_h)
        w = h * target_aspect
    else:
        # Height constrained
        w = float(img_w)
        h = w / target_aspect

    cx = focal_center[0] * img_w if focal_center else img_w / 2.0
    cy = focal_center[1] * img_h if focal_center else img_h / 2.0

    if is_tall or (img_h / img_w > 1.4):
        # Vertical pan for tall webtoon strip with speed cap
        start_w = w
        start_h = h
        start_x = max(0.0, min(float(img_w - start_w), cx - start_w / 2.0))
        start_y = 0.0 # top
        
        end_w = start_w
        end_h = start_h
        end_x = start_x
        max_travel = max(30.0, 120.0 * duration_s)
        end_y = min(max(0.0, float(img_h - end_h)), start_y + max_travel)
        
        return (start_x, start_y, start_w, start_h), (end_x, end_y, end_w, end_h)
    else:
        # Push-in zoom toward focal center
        w0 = min(float(img_w), w)
        h0 = min(float(img_h), h)
        x0 = max(0.0, min(float(img_w - w0), cx - w0 / 2.0))
        y0 = max(0.0, min(float(img_h - h0), cy - h0 / 2.0))
        
        # End window pushed in by zoom_ratio
        w1 = w0 / zoom_ratio
        h1 = h0 / zoom_ratio
        x1 = max(0.0, min(float(img_w - w1), cx - w1 / 2.0))
        y1 = max(0.0, min(float(img_h - h1), cy - h1 / 2.0))
        
        return (x0, y0, w0, h0), (x1, y1, w1, h1)


_FACE_CASCADE = None


def detect_focal_center(img: np.ndarray) -> Optional[Tuple[float, float]]:
    """
    Detects the primary character face/upper-body focal center (cx_norm, cy_norm).
    Uses upper-third bias (0.5, 0.35) when no frontal face is found so heads aren't clipped.
    """
    global _FACE_CASCADE
    h, w = img.shape[:2]
    try:
        if _FACE_CASCADE is None:
            _FACE_CASCADE = cv2.CascadeClassifier(
                cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
            )
        # Resize large strips for fast detection
        scale = min(1.0, 800.0 / max(w, 1))
        small = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale)))) if scale < 1.0 else img
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        faces = _FACE_CASCADE.detectMultiScale(gray, 1.1, 4, minSize=(24, 24))
        if len(faces) > 0:
            # Pick largest face
            fx, fy, fw, fh = max(faces, key=lambda f: f[2] * f[3])
            cx = (fx + fw / 2.0) / small.shape[1]
            # Slight downward offset from face center to include shoulders/expression
            cy = min(0.85, max(0.15, (fy + fh * 0.75) / small.shape[0]))
            return (float(cx), float(cy))
    except Exception:
        pass
    return (0.5, 0.38)


def build_cinema_backdrop(img: np.ndarray, out_w: int, out_h: int) -> np.ndarray:
    """
    Builds a dark, softly blurred 16:9 cinema backdrop from the panel so centered
    portrait panels stand out cleanly without distracting duplicate detail.
    """
    h, w = img.shape[:2]
    scale = max(out_w / max(w, 1), out_h / max(h, 1))
    nw, nh = max(out_w, int(round(w * scale))), max(out_h, int(round(h * scale)))
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    x0 = max(0, (nw - out_w) // 2)
    y0 = max(0, (nh - out_h) // 2)
    cropped = resized[y0:y0 + out_h, x0:x0 + out_w]
    blurred = cv2.GaussianBlur(cropped, (51, 51), 0)
    darkened = (blurred.astype(np.float32) * 0.26).astype(np.uint8)
    return darkened


def render_shot_clip(
    image_path: str,
    audio_path: Optional[str],
    out_video_path: str,
    duration_s: float,
    ffmpeg_exe: str = "ffmpeg",
    out_w: int = 1920,
    out_h: int = 1080,
    fps: int = 30,
    profile: str = "standard",
    overlays: Optional[List[Any]] = None,
    framing_mode: str = "hybrid"
) -> Dict[str, Any]:
    """
    Renders an individual shot to an MP4 video clip:
    1. Loads image and detects face/subject focal center.
    2. Selects Hybrid Option A (centered full-panel over dark cinema backdrop) for
       portrait/square panels in 16:9, or full-bleed face-locked zoom/pan for wide/9:16.
    3. Runs smoothness verification test.
    4. Pipes raw BGR frames to FFmpeg stdin and muxes audio.
    """
    img = cv2.imread(image_path)
    if img is None:
        raise FileNotFoundError(f"Failed to read image at {image_path}")
        
    src_h, src_w = img.shape[:2]
    # Guard against OpenCV warpAffine/remap SHRT_MAX (32767) dimension limit
    max_dim = 24000
    if src_h > max_dim or src_w > max_dim:
        scale = min(max_dim / float(src_h), max_dim / float(src_w))
        new_w = max(1, int(round(src_w * scale)))
        new_h = max(1, int(round(src_h * scale)))
        img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)
        src_h, src_w = img.shape[:2]

    focal_center = detect_focal_center(img)
    src_aspect = src_w / max(float(src_h), 1.0)
    use_cinema_pillar = (framing_mode == "hybrid") and (out_w > out_h) and (src_aspect < 1.25)

    if use_cinema_pillar:
        # Show full portrait/square character cleanly at 1080p height over dark cinema blur
        fg_h = out_h
        # Keep foreground aspect generous (between natural aspect up to 0.85 width ratio)
        fg_aspect = min(1.25, max(src_aspect, 0.72))
        fg_w = min(out_w, max(480, int(round(fg_h * fg_aspect))))
        # Ensure even width for clean centering
        fg_w -= (fg_w % 2)
        fg_x = (out_w - fg_w) // 2
        render_w, render_h = fg_w, fg_h
        backdrop = build_cinema_backdrop(img, out_w, out_h)
        is_tall = (src_h / max(src_w, 1)) > 1.55
    else:
        fg_x = 0
        render_w, render_h = out_w, out_h
        backdrop = None
        is_tall = (src_h / max(src_w, 1)) > 1.35

    start_win, end_win = plan_camera_path(
        src_w, src_h, target_aspect=render_w / float(render_h),
        is_tall=is_tall, focal_center=focal_center, zoom_ratio=1.08, duration_s=duration_s
    )
    
    total_frames = max(1, int(round(duration_s * fps)))
    trajectory = [
        interpolate_camera_window(start_win, end_win, frame_idx / max(1, total_frames - 1))
        for frame_idx in range(total_frames)
    ]
    
    is_smooth, peak_pos, peak_scale = check_camera_smoothness(trajectory, fps=fps)
    if not is_smooth:
        log.warning(f"Shot camera path exceeded smoothness limit (pos: {peak_pos:.1f}, scale: {peak_scale:.2f}). Softening...")
        start_win, end_win = plan_camera_path(
            src_w, src_h, target_aspect=render_w / float(render_h),
            is_tall=False, focal_center=focal_center, zoom_ratio=1.03, duration_s=duration_s
        )
        trajectory = [
            interpolate_camera_window(start_win, end_win, frame_idx / max(1, total_frames - 1))
            for frame_idx in range(total_frames)
        ]
        is_smooth, peak_pos, peak_scale = check_camera_smoothness(trajectory, fps=fps)

    # Encode profile
    crf = "18" if profile == "standard" else ("28" if profile == "preview" else "16")
    preset = "veryfast" if profile == "preview" else "medium"
    
    os.makedirs(os.path.dirname(out_video_path) if os.path.dirname(out_video_path) else ".", exist_ok=True)
    
    # FFmpeg command taking rawvideo on stdin
    cmd = [
        ffmpeg_exe, "-y",
        "-loglevel", "error",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-s", f"{out_w}x{out_h}",
        "-pix_fmt", "bgr24",
        "-r", str(fps),
        "-i", "-", # stdin
    ]
    
    if audio_path and os.path.exists(audio_path):
        cmd.extend(["-i", audio_path, "-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.extend(["-an"])
        
    cmd.extend([
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", crf,
        "-pix_fmt", "yuv420p",
        "-t", f"{duration_s:.3f}",
        out_video_path
    ])
    
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    
    stderr_lines = []
    import threading
    def _drain():
        try:
            for line in iter(proc.stderr.readline, b""):
                stderr_lines.append(line)
        except Exception:
            pass
    drain_thread = threading.Thread(target=_drain, daemon=True)
    drain_thread.start()

    try:
        from agents.layout_caption_engine import draw_overlays_on_frame
        for frame_idx, win in enumerate(trajectory):
            fg_frame = render_camera_frame(img, win, out_w=render_w, out_h=render_h)
            if backdrop is not None:
                frame = backdrop.copy()
                frame[:, fg_x:fg_x + render_w] = fg_frame
                # Subtle dark edge border separating foreground from cinema backdrop
                cv2.line(frame, (fg_x, 0), (fg_x, out_h), (18, 18, 22), 3)
                cv2.line(frame, (fg_x + render_w - 1, 0), (fg_x + render_w - 1, out_h), (18, 18, 22), 3)
            else:
                frame = fg_frame
            if overlays:
                frame = draw_overlays_on_frame(frame, overlays, frame_idx / float(fps))
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        proc.wait(timeout=60)
        drain_thread.join(timeout=2)
        stderr = b"".join(stderr_lines).decode("utf-8", errors="replace")
    except Exception as e:
        proc.kill()
        raise RuntimeError(f"FFmpeg frame pipe failed: {e}")
        
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg failed with exit code {proc.returncode}: {stderr[:300]}")
        
    return {
        "out_path": out_video_path,
        "duration_s": duration_s,
        "frames": total_frames,
        "peak_pos_accel": peak_pos,
        "is_smooth": is_smooth,
        "profile": profile
    }
