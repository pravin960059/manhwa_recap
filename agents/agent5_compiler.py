import os
import json
import random
import subprocess
import tempfile
import time
import numpy as np
from PIL import Image
from moviepy.editor import AudioFileClip, CompositeAudioClip, vfx

# ---------------------------------------------------------------------------
# Configuration loader
# ---------------------------------------------------------------------------
def _load_compiler_config():
    """Load settings from config/settings.json with sensible defaults."""
    defaults = {
        "output_fps": 30,
        "ken_burns_zoom_rate": 0.0004,
        "video_resolution": "1920x1080",
        "bgm_volume": 0.19,
        "use_focal_heuristic": True,
    }
    config_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config", "settings.json")
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                defaults.update({k: v for k, v in cfg.items() if v is not None})
        except Exception:
            pass
    return defaults

# ---------------------------------------------------------------------------
# GPU-accelerated focal point detection
# ---------------------------------------------------------------------------
def estimate_focal_point_gpu(image_path):
    """GPU-accelerated focal point estimation using gradient saliency.
    
    Returns (x_pct, y_pct) in 0-1 range. Falls back to CPU if no CUDA.
    """
    try:
        import torch
        device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
        
        img = Image.open(image_path).convert("L")
        arr = torch.tensor(np.array(img, dtype=np.float32), device=device)
        
        # Compute gradients on GPU
        gy = torch.diff(arr, dim=0, prepend=arr[:1, :])
        gx = torch.diff(arr, dim=1, prepend=arr[:, :1])
        saliency = torch.hypot(gx[:arr.shape[0], :arr.shape[1]], gy[:arr.shape[0], :arr.shape[1]])
        
        threshold = saliency.mean() + saliency.std()
        mask = saliency > threshold
        ys, xs = torch.where(mask)
        
        if xs.numel() == 0:
            return 0.5, 0.5
        
        # Bias Y towards top (20th percentile) to keep character heads in frame
        y_focal = float(torch.quantile(ys.float(), 0.2)) / arr.shape[0]
        x_focal = float(xs.float().mean()) / arr.shape[1]
        return x_focal, y_focal
    except Exception:
        return 0.5, 0.5

# ---------------------------------------------------------------------------
# GPU-accelerated blurred padded image
# ---------------------------------------------------------------------------
def create_blurred_padded_image_gpu(image_path, target_size=(1920, 1080), device=None):
    """Pads image to 16:9 target_size with heavily blurred background on GPU.
    
    Returns a numpy array (H, W, 3) uint8 — ready for GPU Ken Burns directly.
    No PIL conversion or JPEG temp file needed.
    """
    import torch
    from torchvision.transforms import functional as F
    
    if device is None:
        device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    
    img = Image.open(image_path).convert('RGB')
    tensor_img = F.to_tensor(img).to(device)
    
    target_aspect = target_size[0] / target_size[1]
    img_aspect = img.width / img.height
    
    if abs(target_aspect - img_aspect) < 0.05:
        res_tensor = F.resize(tensor_img, [target_size[1], target_size[0]],
                              interpolation=F.InterpolationMode.BICUBIC, antialias=True)
        return (res_tensor.permute(1, 2, 0).clamp(0, 1) * 255).byte().cpu().numpy()
        
    if img_aspect > target_aspect:
        scale = target_size[1] / img.height
    else:
        scale = target_size[0] / img.width
        
    bg_size = (int(img.height * scale), int(img.width * scale))
    bg_tensor = F.resize(tensor_img, bg_size, interpolation=F.InterpolationMode.BICUBIC, antialias=True)
    
    left = (bg_tensor.shape[2] - target_size[0]) // 2
    top = (bg_tensor.shape[1] - target_size[1]) // 2
    bg_tensor = F.crop(bg_tensor, top, left, target_size[1], target_size[0])
    
    # 101x101 kernel blur on GPU
    bg_tensor = F.gaussian_blur(bg_tensor, kernel_size=[101, 101], sigma=[25.0, 25.0])
    
    if img_aspect > target_aspect:
        fg_scale = target_size[0] / img.width
    else:
        fg_scale = target_size[1] / img.height
        
    fg_size = (int(img.height * fg_scale), int(img.width * fg_scale))
    fg_tensor = F.resize(tensor_img, fg_size, interpolation=F.InterpolationMode.BICUBIC, antialias=True)
    
    paste_x = (target_size[0] - fg_tensor.shape[2]) // 2
    paste_y = (target_size[1] - fg_tensor.shape[1]) // 2
    
    composite_tensor = bg_tensor.clone()
    composite_tensor[:, paste_y:paste_y+fg_tensor.shape[1], paste_x:paste_x+fg_tensor.shape[2]] = fg_tensor
    
    return (composite_tensor.permute(1, 2, 0).clamp(0, 1) * 255).byte().cpu().numpy()


def batch_prepare_panels_gpu(panel_paths, target_size=(1920, 1080)):
    """Batch-process all panels on GPU in one session.
    
    Keeps the GPU warm (single CUDA context) and avoids per-panel kernel launch overhead.
    Returns dict mapping panel_path -> numpy array (H, W, 3) uint8.
    """
    import torch
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    
    print(f"[AGENT 5] Batch GPU panel prep: {len(panel_paths)} panels on {device}")
    t0 = time.time()
    
    results = {}
    for path in panel_paths:
        results[path] = create_blurred_padded_image_gpu(path, target_size, device=device)
    
    if device.type == 'cuda':
        torch.cuda.empty_cache()
    
    elapsed = time.time() - t0
    print(f"[AGENT 5] Batch GPU panel prep done in {elapsed:.1f}s ({elapsed/max(len(panel_paths),1):.2f}s/panel)")
    return results


# ---------------------------------------------------------------------------
# GPU Ken Burns frame renderer
# ---------------------------------------------------------------------------
def gpu_ken_burns_to_pipe(panel_np, duration, fps, zoom_in, zoom_delta,
                          target_size, ffmpeg_stdin, device=None):
    """Render Ken Burns zoom frames entirely on GPU and pipe to FFmpeg.
    
    This replaces MoviePy's CPU-based resize lambda with PyTorch GPU rendering.
    BICUBIC with antialias produces equivalent quality to PIL Lanczos — 
    smooth, no shaking, no artifacts.
    
    Args:
        panel_np: numpy array (H, W, 3) uint8 — the prepared panel image
        duration: seconds this panel is shown
        fps: frames per second
        zoom_in: True for zoom-in, False for zoom-out
        zoom_delta: total zoom range (e.g. 0.08 means zoom from 1.0 to 1.08)
        target_size: (width, height) tuple
        ffmpeg_stdin: writable pipe to FFmpeg subprocess
        device: torch device
    
    Returns: number of frames written
    """
    import torch
    from torchvision.transforms import functional as F
    
    if device is None:
        device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    
    # Load panel as GPU tensor (3, H, W) float32 [0, 1]
    tensor = torch.from_numpy(panel_np).permute(2, 0, 1).float().to(device) / 255.0
    
    num_frames = max(int(duration * fps), 1)
    target_w, target_h = target_size
    
    for i in range(num_frames):
        t = i / max(num_frames - 1, 1)
        
        if zoom_in:
            scale = 1.0 + zoom_delta * t
        else:
            scale = 1.0 + zoom_delta * (1.0 - t)
        
        # Resize on GPU (BICUBIC with antialias = equivalent to Lanczos, smooth)
        new_h = int(target_h * scale)
        new_w = int(target_w * scale)
        resized = F.resize(tensor, [new_h, new_w],
                          interpolation=F.InterpolationMode.BICUBIC, antialias=True)
        
        # Center crop on GPU
        cy, cx = new_h // 2, new_w // 2
        half_h, half_w = target_h // 2, target_w // 2
        cropped = resized[:, cy - half_h:cy + half_h, cx - half_w:cx + half_w]
        
        # Ensure exact target size (handle off-by-one from integer rounding)
        if cropped.shape[1] != target_h or cropped.shape[2] != target_w:
            cropped = F.resize(cropped, [target_h, target_w],
                              interpolation=F.InterpolationMode.BICUBIC, antialias=True)
        
        # Convert to raw bytes and pipe to FFmpeg (GPU → CPU → pipe)
        frame_bytes = (cropped.permute(1, 2, 0).clamp(0, 1) * 255).byte().cpu().numpy().tobytes()
        ffmpeg_stdin.write(frame_bytes)
    
    return num_frames


# ---------------------------------------------------------------------------
# Audio asset helper
# ---------------------------------------------------------------------------
def get_audio_asset(category, tag):
    asset_dir = os.path.join("assets", category)
    if not os.path.exists(asset_dir): return None
    files = [f for f in os.listdir(asset_dir) if tag.lower() in f.lower() and f.endswith(('.mp3', '.wav'))]
    if files: return os.path.join(asset_dir, random.choice(files))
    all_files = [f for f in os.listdir(asset_dir) if f.endswith(('.mp3', '.wav'))]
    if all_files: return os.path.join(asset_dir, random.choice(all_files))
    return None


# ---------------------------------------------------------------------------
# Main compilation pipeline — fully GPU-accelerated
# ---------------------------------------------------------------------------
def compile_video(script_json: str, audio_dir: str, panels_dir: str, output_mp4: str):
    compile_start = time.time()
    print("[AGENT 5] Starting GPU-Optimized Video Compilation...")
    os.makedirs(os.path.dirname(output_mp4), exist_ok=True)
    
    import torch
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    print(f"[AGENT 5] Using device: {device}" +
          (f" ({torch.cuda.get_device_name(0)})" if device.type == 'cuda' else ""))
    
    # Load config
    config = _load_compiler_config()
    fps = config.get("output_fps", 30)
    zoom_rate = config.get("ken_burns_zoom_rate", 0.0004)
    bgm_volume = config.get("bgm_volume", 0.19)
    use_focal = config.get("use_focal_heuristic", True)
    res_str = config.get("video_resolution", "1920x1080")
    target_w, target_h = [int(x) for x in res_str.split("x")]
    target_size = (target_w, target_h)
    
    # Zoom delta for Ken Burns
    zoom_delta = max(0.05, min(0.15, zoom_rate * fps * 5))
    
    with open(script_json, "r", encoding="utf-8") as f:
        script = json.load(f).get("script", [])
        
    # Group by panel_id
    grouped_script = []
    for i, panel in enumerate(script):
        if panel.get("skip"): continue
        if not grouped_script or grouped_script[-1]["panel_id"] != panel.get("panel_id"):
            grouped_script.append({"panel_id": panel.get("panel_id"), "panels": [(i, panel)]})
        else:
            grouped_script[-1]["panels"].append((i, panel))
    
    # -----------------------------------------------------------------------
    # Phase 1: Resolve panel paths
    # -----------------------------------------------------------------------
    panel_path_map = {}
    for group_idx, group in enumerate(grouped_script):
        panel_id = group["panel_id"]
        panel_path = os.path.join(panels_dir, f"panel_{panel_id:04d}.png")
        if not os.path.exists(panel_path): panel_path = os.path.join(panels_dir, f"panel_{panel_id:04d}.jpg")
        if not os.path.exists(panel_path): panel_path = os.path.join(panels_dir, f"panel_{group_idx+1:04d}.png")
        if not os.path.exists(panel_path): panel_path = os.path.join(panels_dir, f"panel_{group_idx+1:04d}.jpg")
        
        if os.path.exists(panel_path):
            panel_path_map[group_idx] = panel_path
        else:
            print(f"[AGENT 5] WARNING: Missing image for panel {panel_id}")
    
    # -----------------------------------------------------------------------
    # Phase 2: Batch GPU panel preparation (all panels at once)
    # -----------------------------------------------------------------------
    unique_paths = list(set(panel_path_map.values()))
    prepared_panels = batch_prepare_panels_gpu(unique_paths, target_size)
    
    # Compute focal points on GPU (batch)
    focal_points = {}
    if use_focal:
        print("[AGENT 5] Computing focal points on GPU...")
        t_focal = time.time()
        for path in unique_paths:
            focal_points[path] = estimate_focal_point_gpu(path)
        print(f"[AGENT 5] Focal points computed in {time.time()-t_focal:.1f}s")
    
    # -----------------------------------------------------------------------
    # Phase 3: Build audio timeline (MoviePy — great for audio mixing)
    # -----------------------------------------------------------------------
    print("[AGENT 5] Building audio timeline...")
    audio_clips = []
    current_time = 0.0
    
    # Store per-group rendering info: (panel_path, duration, zoom_in)
    render_queue = []
    
    for group_idx, group in enumerate(grouped_script):
        if group_idx not in panel_path_map:
            continue
            
        panel_path = panel_path_map[group_idx]
        group_duration = 0.0
        
        # Audio Compilation
        for orig_idx, panel in group["panels"]:
            voice_path = os.path.join(audio_dir, f"audio_{orig_idx:04d}.wav")
            
            voice_clip = None
            if os.path.exists(voice_path):
                voice_clip = AudioFileClip(voice_path)
                
            weight = panel.get("screen_time_weight", 1.0)
            
            if voice_clip:
                start_t = current_time + group_duration
                voice_clip = voice_clip.set_start(start_t).volumex(1.0)
                audio_clips.append(voice_clip)
                panel_duration = voice_clip.duration + 0.3
            else:
                panel_duration = 2.0 * weight
                
            sfx_tag = panel.get("sfx_cue", "NONE")
            if sfx_tag != "NONE":
                sfx_path = get_audio_asset("sfx", sfx_tag)
                if sfx_path:
                    sfx_clip = AudioFileClip(sfx_path).set_start(current_time + group_duration).volumex(0.6)
                    audio_clips.append(sfx_clip)
                    
            group_duration += panel_duration

        music_tag = group["panels"][0][1].get("music_cue", "SILENCE")
        if music_tag != "SILENCE":
            music_path = get_audio_asset("music", music_tag)
            if music_path:
                raw_music = AudioFileClip(music_path)
                music_clip = raw_music.fx(vfx.loop, duration=group_duration).set_start(current_time).volumex(bgm_volume)
                audio_clips.append(music_clip)
        
        # Queue this panel for GPU rendering
        zoom_in = random.choice([True, False])
        render_queue.append({
            "panel_path": panel_path,
            "duration": group_duration,
            "zoom_in": zoom_in,
            "group_idx": group_idx,
        })
        
        current_time += group_duration
    
    total_duration = current_time
    total_frames = int(total_duration * fps)
    print(f"[AGENT 5] Video: {total_duration:.1f}s, {total_frames} frames at {fps}fps, {len(render_queue)} panels")
    
    # -----------------------------------------------------------------------
    # Phase 4: Write audio to temp file (MoviePy)
    # -----------------------------------------------------------------------
    temp_dir = tempfile.mkdtemp()
    audio_path = os.path.join(temp_dir, "mixed_audio.wav")
    
    if audio_clips:
        print("[AGENT 5] Mixing audio tracks...")
        final_audio = CompositeAudioClip(audio_clips)
        final_audio.write_audiofile(audio_path, fps=44100, logger=None)
        print(f"[AGENT 5] Audio mixed ({total_duration:.1f}s)")
    else:
        # Generate silence
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi", "-i",
            f"anullsrc=r=44100:cl=stereo",
            "-t", str(total_duration), audio_path
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    
    # -----------------------------------------------------------------------
    # Phase 5: GPU Ken Burns rendering → piped directly to FFmpeg NVENC
    # -----------------------------------------------------------------------
    print(f"[AGENT 5] Starting GPU Ken Burns render + NVENC encode pipeline...")
    t_render = time.time()
    
    ffmpeg_stderr_file = open(os.path.join(temp_dir, "ffmpeg_stderr.log"), "w")
    
    # Start FFmpeg NVENC subprocess with raw video input from pipe
    ffmpeg_cmd = [
        "ffmpeg", "-y",
        # Raw video input from pipe
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-s", f"{target_w}x{target_h}",
        "-pix_fmt", "rgb24",
        "-r", str(fps),
        "-i", "-",              # stdin = raw frames
        # Audio input
        "-i", audio_path,
        # Video encoding: NVENC GPU
        "-c:v", "h264_nvenc",
        "-preset", "p4",       # Good speed/quality for YouTube
        "-rc", "vbr",
        "-cq", "20",
        "-b:v", "8M",
        "-maxrate", "12M",
        "-bufsize", "16M",
        "-profile:v", "high",
        "-level", "4.1",
        "-pix_fmt", "yuv420p",
        # Audio encoding
        "-c:a", "aac",
        "-b:a", "192k",
        # Sync
        "-shortest",
        output_mp4
    ]
    
    ffmpeg_proc = subprocess.Popen(
        ffmpeg_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=ffmpeg_stderr_file,
    )
    
    # Render each panel's Ken Burns frames on GPU and pipe to FFmpeg
    frames_written = 0
    for idx, item in enumerate(render_queue):
        panel_np = prepared_panels[item["panel_path"]]
        n = gpu_ken_burns_to_pipe(
            panel_np=panel_np,
            duration=item["duration"],
            fps=fps,
            zoom_in=item["zoom_in"],
            zoom_delta=zoom_delta,
            target_size=target_size,
            ffmpeg_stdin=ffmpeg_proc.stdin,
            device=device,
        )
        frames_written += n
        
        if (idx + 1) % 10 == 0 or idx == len(render_queue) - 1:
            elapsed = time.time() - t_render
            render_fps = frames_written / max(elapsed, 0.001)
            print(f"[AGENT 5] Rendered panel {idx+1}/{len(render_queue)} | "
                  f"{frames_written}/{total_frames} frames | {render_fps:.1f} fps")
    
    # Close pipe and wait for FFmpeg
    ffmpeg_proc.stdin.close()
    ffmpeg_proc.wait()
    ffmpeg_stderr_file.close()
    
    render_time = time.time() - t_render
    
    if ffmpeg_proc.returncode != 0:
        print(f"[AGENT 5] WARNING: FFmpeg returned code {ffmpeg_proc.returncode}")
        try:
            with open(os.path.join(temp_dir, "ffmpeg_stderr.log"), "r") as f:
                stderr_out = f.read()
                if stderr_out:
                    print(f"[AGENT 5] FFmpeg stderr (last 500 chars): {stderr_out[-500:]}")
        except Exception:
            pass
    
    # Cleanup
    try:
        os.remove(audio_path)
        os.rmdir(temp_dir)
    except OSError:
        pass
    
    # Free GPU memory
    if device.type == 'cuda':
        torch.cuda.empty_cache()
    
    total_time = time.time() - compile_start
    
    print(f"\n[AGENT 5] === Compilation Summary ===")
    print(f"  GPU render + NVENC encode: {render_time:.1f}s ({frames_written/max(render_time,0.001):.1f} fps)")
    print(f"  Total compilation time:    {total_time:.1f}s ({total_time/60:.1f} min)")
    print(f"  Output: {output_mp4}")
    print(f"  Frames: {frames_written} | Duration: {total_duration:.1f}s | FPS: {fps}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--audio-dir", required=True)
    parser.add_argument("--panels-dir", required=True)
    parser.add_argument("--out-mp4", required=True)
    args = parser.parse_args()
    compile_video(args.script, args.audio_dir, args.panels_dir, args.out_mp4)
