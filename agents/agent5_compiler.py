import os
import json
import subprocess
import tempfile
import cv2
from agents.common import load_config, get_logger, get_ffmpeg_path, get_ffprobe_path

log = get_logger("agent5")

face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')

def get_focal_point(image_path):
    img = cv2.imread(image_path)
    if img is None:
        return 0.5, 0.5, 1920, 1080
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    faces = face_cascade.detectMultiScale(gray, 1.1, 4)
    if len(faces) > 0:
        faces = sorted(faces, key=lambda f: f[2]*f[3], reverse=True)
        x, y, w, h = faces[0]
        return (x + w/2) / img.shape[1], (y + h/2) / img.shape[0], img.shape[1], img.shape[0]
    return 0.5, 0.5, img.shape[1], img.shape[0]

def get_audio_duration(audio_path):
    ffprobe = get_ffprobe_path()
    cmd = [ffprobe, "-v", "error", "-show_entries", "format=duration",
           "-of", "default=noprint_wrappers=1:nokey=1", audio_path]
    result = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return float(result.stdout.strip())
    except (ValueError, TypeError):
        return 0.0

_ENCODER_CACHE = None

def _detect_encoder(ffmpeg):
    """Pick the best available H.264 encoder for this machine.

    Prefers hardware encoders (Intel Quick Sync on Arc/iGPU, then NVENC, then AMD AMF)
    and falls back to CPU libx264. Override with config "video_encoder" ("auto" default,
    or a literal encoder name like "libx264" to force CPU)."""
    global _ENCODER_CACHE
    if _ENCODER_CACHE is not None:
        return _ENCODER_CACHE
    override = (load_config().get("video_encoder") or "auto").lower()
    if override and override != "auto":
        _ENCODER_CACHE = override
        log.info(f"Video encoder (config override): {_ENCODER_CACHE}")
        return _ENCODER_CACHE
    try:
        result = subprocess.run([ffmpeg, "-hide_banner", "-encoders"],
                                capture_output=True, text=True, timeout=10)
        enc = result.stdout
    except Exception:
        enc = ""
    for candidate in ("h264_qsv", "h264_nvenc", "h264_amf"):
        if candidate in enc:
            _ENCODER_CACHE = candidate
            break
    else:
        _ENCODER_CACHE = "libx264"
    log.info(f"Video encoder auto-selected: {_ENCODER_CACHE}")
    return _ENCODER_CACHE

def video_encoder_args(ffmpeg, quality):
    """Return `-c:v ...` args for the best encoder. `quality` is a CRF-like number
    (lower = better); mapped to each encoder's native quality control."""
    enc = _detect_encoder(ffmpeg)
    if enc == "h264_qsv":
        # QSV uses ICQ via -global_quality; -preset here maps to the QSV target-usage
        return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", str(quality)]
    if enc == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", str(quality)]
    if enc == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp",
                "-qp_i", str(quality), "-qp_p", str(quality)]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(quality)]

def _find_panel(panels_dir, panel_id, g_idx):
    for fmt in [f"panel_{panel_id:04d}.png", f"panel_{panel_id:04d}.jpg",
                f"panel_{panel_id:03d}.png", f"panel_{panel_id:03d}.jpg",
                f"panel_{g_idx+1:04d}.png", f"panel_{g_idx+1:04d}.jpg",
                f"panel_{g_idx+1:03d}.png", f"panel_{g_idx+1:03d}.jpg",
                f"panel_{panel_id}.png", f"panel_{panel_id}.jpg",
                f"panel_{panel_id:04d}_slice.png", f"panel_{panel_id:04d}_slice.jpg",
                f"panel_{panel_id:03d}_slice.png", f"panel_{panel_id:03d}_slice.jpg"]:
        path = os.path.join(panels_dir, fmt)
        if os.path.exists(path):
            return path
    return None

def _find_asset(category, tag):
    for root, dirs, files in os.walk(os.path.join("assets", category)):
        for fname in files:
            if tag.lower() in fname.lower() and fname.endswith(('.mp3', '.wav')):
                return os.path.join(root, fname)
    return None

def _render_clip(ffmpeg, panel_path, audio_paths, group_duration, fps, width, height, focal, zoom_in, zoom_end, out_path, img_w=1920, img_h=1080):
    """
    Render a single clip with sub-pixel Virtual Camera (zero zoompan jitter)
    with automatic fallback to Ken Burns filter graph.
    """
    # 1. Preferred: Python Virtual Camera with sub-pixel affine warp (Section 9)
    try:
        from agents.virtual_camera import render_shot_clip
        primary_audio = audio_paths[0] if (audio_paths and os.path.exists(audio_paths[0])) else None
        stats = render_shot_clip(
            image_path=panel_path,
            audio_path=primary_audio,
            out_video_path=out_path,
            duration_s=group_duration,
            ffmpeg_exe=ffmpeg,
            out_w=width,
            out_h=height,
            fps=fps,
            profile="standard"
        )
        if os.path.exists(out_path) and os.path.getsize(out_path) > 1000:
            log.info(f"Virtual camera rendered {out_path} (smooth: {stats.get('is_smooth', True)})")
            return True
    except Exception as e:
        log.warning(f"Virtual camera rendering failed ({e}), falling back to legacy filter graph.")

    split_filter = "[0:v]split=2[bg_in][fg_in];"
    # Background filter: Scale same panel to fill screen and apply gaussian boxblur + brightness dimming for empty sides
    bg_filter = (
        f"[bg_in]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
        f"boxblur=25:5,eq=brightness=-0.15:saturation=1.1,setsar=1[bg];"
    )
    if img_h / img_w > 1.2:
        # Tall image -> Fit vertically with smooth vertical pan over Blurred Panel BG
        fg_filter = (
            f"[fg_in]scale=-2:{height}:flags=lanczos,pad=max(iw\\,{width}):max(ih\\,{height}):(ow-iw)/2:(oh-ih)/2,setsar=1,"
            f"zoompan=z='if(lte(zoom\\,{zoom_end})\\,zoom+0.0015\\,{zoom_end})':"
            f"x='(iw-{width})/2':y='(ih-{height})*(t/{group_duration})':"
            f"d={int(group_duration * fps)}:s={width}x{height}[fg];"
        )
        overlay_filter = f"[bg][fg]overlay=x='(W-w)/2':y='(H-h)/2'[v]"
    else:
        # Standard image -> Fit vertically in screen with Ken Burns zoom over Blurred Panel BG
        fg_filter = (
            f"[fg_in]scale=-2:{height}:flags=lanczos,pad=max(iw\\,{width}):max(ih\\,{height}):(ow-iw)/2:(oh-ih)/2,setsar=1,"
            f"zoompan=z='if(lte(zoom\\,{zoom_end})\\,zoom+0.001\\,{zoom_end})':"
            f"x='(iw-{width})/2':y='(ih-{height})/2':"
            f"d={int(group_duration * fps)}:s={width}x{height}[fg];"
        )
        overlay_filter = f"[bg][fg]overlay=(W-w)/2:(H-h)/2[v]"

    vf = split_filter + bg_filter + fg_filter + overlay_filter

    cmd = [ffmpeg, "-y", "-loop", "1", "-framerate", str(fps), "-t", f"{group_duration:.3f}", "-i", panel_path]

    aindex = 0
    audio_labels = []
    for vpath in audio_paths:
        if os.path.exists(vpath):
            cmd += ["-i", vpath]
            audio_labels.append(f"[{aindex+1}:a]")
            aindex += 1

    if audio_labels:
        if len(audio_labels) == 1:
            amix = f"{audio_labels[0]}apad,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[amix]"
        else:
            amix = f"{''.join(audio_labels)}amix=inputs={len(audio_labels)}:duration=first:dropout_transition=2,apad,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[amix]"
        cmd += ["-filter_complex", f"{vf}; {amix}", "-map", "[v]", "-map", "[amix]"]
    else:
        silent_wav = os.path.join("workspace", "silent.wav")
        if not os.path.exists(silent_wav):
            from scratch.make_silent_wav import create_silent_wav
            create_silent_wav(silent_wav)
        cmd += ["-stream_loop", "-1", "-i", silent_wav]
        amix = f"[1:a]atrim=0:{group_duration:.3f},aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[amix]"
        cmd += ["-filter_complex", f"{vf}; {amix}", "-map", "[v]", "-map", "[amix]"]

    cmd += video_encoder_args(ffmpeg, 20)
    cmd += ["-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p", "-t", f"{group_duration:.3f}", out_path]

    startupinfo = None
    if os.name == 'nt':
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

    log.debug(f"Running ffmpeg: {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True, startupinfo=startupinfo, timeout=600)
    if result.returncode != 0:
        log.warning(f"Hardware clip render failed, retrying with CPU libx264...")
        # Fallback to libx264 CPU encoder
        cpu_cmd = []
        skip_enc = False
        for arg in cmd:
            if arg == "-c:v":
                cpu_cmd.extend(["-c:v", "libx264", "-crf", "20", "-preset", "veryfast"])
                skip_enc = True
            elif skip_enc:
                if arg in ["h264_qsv", "h264_nvenc", "h264_amf", "-preset", "veryfast", "-global_quality", "20"]:
                    continue
                skip_enc = False
                cpu_cmd.append(arg)
            else:
                cpu_cmd.append(arg)
        result = subprocess.run(cpu_cmd, capture_output=True, text=True, startupinfo=startupinfo, timeout=600)
        if result.returncode != 0:
            log.warning(f"Clip render failed on fallback: {result.stderr[-500:]}\nCommand was: {' '.join(cpu_cmd)}")
            return False
    return True

def compile_video(script_json, audio_dir, panels_dir, output_mp4, ass_file=None):
    log.info("Starting FFmpeg video compilation...")
    ffmpeg = get_ffmpeg_path()
    os.makedirs(os.path.dirname(output_mp4), exist_ok=True)

    with open(script_json, "r", encoding="utf-8") as f:
        data = json.load(f)
    script = data.get("script", [])

    config = load_config()
    fps = config.get("output_fps", 30)
    width, height = 1920, 1080

    grouped = []
    for i, panel in enumerate(script):
        if panel.get("skip"):
            continue
        if not grouped or grouped[-1]["panel_id"] != panel.get("panel_id"):
            grouped.append({
                "panel_id": panel.get("panel_id"),
                "panels": [(i, panel)]
            })
        else:
            grouped[-1]["panels"].append((i, panel))

    clips_dir = os.path.join(os.path.dirname(output_mp4), "_clips")
    os.makedirs(clips_dir, exist_ok=True)
    clip_paths = []

    for g_idx, group in enumerate(grouped):
        panel_id = group["panel_id"]
        panel_path = _find_panel(panels_dir, panel_id, g_idx)
        if not panel_path:
            log.warning(f"Missing panel {panel_id}, skipping")
            continue

        group_duration = 0.0
        group_audio = []
        from scratch.make_silent_wav import create_silent_wav
        for orig_idx, panel in group["panels"]:
            voice_path = os.path.join(audio_dir, f"audio_{orig_idx:04d}.wav")
            weight = panel.get("screen_time_weight", 1.0)
            if os.path.exists(voice_path):
                dur = get_audio_duration(voice_path)
                if dur > 0.05:
                    group_duration += dur + 0.3
                    group_audio.append(voice_path)
                else:
                    silent_len = 2.0 * weight
                    temp_silent = os.path.join(audio_dir, f"silent_{orig_idx:04d}.wav")
                    create_silent_wav(temp_silent, duration_sec=silent_len)
                    group_duration += silent_len
                    group_audio.append(temp_silent)
            else:
                silent_len = 2.0 * weight
                temp_silent = os.path.join(audio_dir, f"silent_{orig_idx:04d}.wav")
                create_silent_wav(temp_silent, duration_sec=silent_len)
                group_duration += silent_len
                group_audio.append(temp_silent)

        if group_duration <= 0:
            group_duration = 2.0

        focal_x, focal_y, img_w, img_h = get_focal_point(panel_path)
        zoom_end = min(1.0 + config.get("ken_burns_zoom_rate", 0.0003) * group_duration * fps, 1.25)
        zoom_in = g_idx % 2 == 0

        clip_path = os.path.join(clips_dir, f"clip_{g_idx:04d}.mp4")
        ok = _render_clip(ffmpeg, panel_path, group_audio, group_duration, fps, width, height, focal_x, zoom_in, zoom_end, clip_path, img_w, img_h)
        if ok:
            clip_paths.append(clip_path)

    if not clip_paths:
        log.error("No clips rendered")
        return

    concat_file = os.path.join(os.path.dirname(output_mp4), "_concat.txt")
    with open(concat_file, "w", encoding="utf-8") as f:
        f.write("ffconcat version 1.0\n")
        for cp in clip_paths:
            safe = os.path.abspath(cp).replace("\\", "/")
            f.write(f"file '{safe}'\n")

    tmp_output = output_mp4 + ".tmp.mp4"
    venc = video_encoder_args(ffmpeg, 18)
    base_in = [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", concat_file]
    tail = ["-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", tmp_output]

    if ass_file and os.path.exists(ass_file):
        abs_ass = os.path.abspath(ass_file).replace('\\', '/').replace(':', '\\:')
        cmd = base_in + venc + ["-vf", f"subtitles='{abs_ass}'"] + tail
    else:
        cmd = base_in + venc + tail

    total_duration = len(clip_paths) * 3.0
    log.info(f"Concatenating {len(clip_paths)} clips...")

    startupinfo = None
    if os.name == 'nt':
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, startupinfo=startupinfo, timeout=7200)
        if result.returncode != 0:
            log.error(f"Concat failed: {result.stderr[-2000:]}")
            raise RuntimeError(f"FFmpeg concat failed with code {result.returncode}")
    except subprocess.TimeoutExpired:
        log.error("FFmpeg concat timed out")
        raise RuntimeError("FFmpeg concat timed out")
    finally:
        if os.path.exists(concat_file):
            os.remove(concat_file)

    for cp in clip_paths:
        try:
            os.remove(cp)
        except Exception:
            pass
    try:
        os.rmdir(clips_dir)
    except Exception:
        pass

    if os.path.exists(tmp_output):
        if os.path.exists(output_mp4):
            os.remove(output_mp4)
        os.rename(tmp_output, output_mp4)

    size_mb = os.path.getsize(output_mp4) / (1024 * 1024)
    log.info(f"Video compiled: {output_mp4} ({size_mb:.1f} MB)")
    return output_mp4

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--audio-dir", required=True)
    parser.add_argument("--panels-dir", required=True)
    parser.add_argument("--out-mp4", required=True)
    parser.add_argument("--ass", help="Path to .ass subtitle file")
    args = parser.parse_args()
    compile_video(args.script, args.audio_dir, args.panels_dir, args.out_mp4, args.ass)
