"""Generates crisp 1920x1080@30fps YouTube Subscribe/Like Mid-Roll & Outro CTA clips."""
import os
import math
import subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

from agents.audio_engine import AudioSynthesizer
from agents.unified_database import init_registry, get_db_connection

FONT_BOLD = r"C:\Windows\Fonts\arialbd.ttf"
FONT_REG = r"C:\Windows\Fonts\arial.ttf"


def _render_cta_card(title: str, subtitle: str, badge_text: str, out_png: str, w: int = 1920, h: int = 1080) -> None:
    img = Image.new("RGB", (w, h), (12, 14, 22))
    draw = ImageDraw.Draw(img)

    # Subtle radial-style dark blue/gold accent bars
    draw.rectangle([0, 0, w, 10], fill=(235, 180, 40))
    draw.rectangle([0, h - 10, w, h], fill=(235, 180, 40))

    try:
        f_title = ImageFont.truetype(FONT_BOLD, 74)
        f_sub = ImageFont.truetype(FONT_REG, 44)
        f_badge = ImageFont.truetype(FONT_BOLD, 46)
    except Exception:
        f_title = f_sub = f_badge = ImageFont.load_default()

    # Center title
    tb = draw.textbbox((0, 0), title, font=f_title)
    tw = tb[2] - tb[0]
    draw.text(((w - tw) // 2, 310), title, font=f_title, fill=(255, 255, 255))

    # Center subtitle
    sb = draw.textbbox((0, 0), subtitle, font=f_sub)
    sw = sb[2] - sb[0]
    draw.text(((w - sw) // 2, 420), subtitle, font=f_sub, fill=(220, 225, 235))

    # YouTube-red Subscribe pill button
    bb = draw.textbbox((0, 0), badge_text, font=f_badge)
    bw, bh = bb[2] - bb[0], bb[3] - bb[1]
    pad_x, pad_y = 60, 28
    bx1 = (w - (bw + 2 * pad_x)) // 2
    by1 = 560
    bx2 = bx1 + bw + 2 * pad_x
    by2 = by1 + bh + 2 * pad_y
    draw.rounded_rectangle([bx1, by1, bx2, by2], radius=24, fill=(220, 25, 25), outline=(255, 215, 0), width=4)
    draw.text((bx1 + pad_x, by1 + pad_y - 4), badge_text, font=f_badge, fill=(255, 255, 255))

    img.save(out_png, format="PNG")


def build_cta_clip(
    shot_id: str,
    narration: str,
    card_title: str,
    card_subtitle: str,
    badge_text: str,
    work_dir: str,
    db_path: str,
) -> str:
    os.makedirs(work_dir, exist_ok=True)
    init_registry(db_path=db_path)
    conn = get_db_connection(db_path)
    conn.execute("INSERT OR IGNORE INTO chapters (id, series, number, source_hash) VALUES ('cta_ch', 'CTA', 0, 'cta')")
    row = conn.execute("SELECT COALESCE(MAX(idx), 0) + 1 FROM shots WHERE chapter_id = 'cta_ch'").fetchone()
    next_idx = int(row[0]) if row else 1
    conn.execute("INSERT OR IGNORE INTO shots (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h) VALUES (?, 'cta_ch', ?, 0, 0, 1920, 1080)", (shot_id, next_idx))
    conn.commit()
    conn.close()
    synth = AudioSynthesizer(db_path=db_path, output_dir=os.path.join(work_dir, "audio"))
    ares = synth.synthesize_line(shot_id=shot_id, text=narration, force_narrator=True, pad_s=0.2)
    dur = max(3.5, float(ares["shot_duration_s"]))

    png_path = os.path.join(work_dir, f"{shot_id}.png")
    mp4_path = os.path.join(work_dir, f"{shot_id}.mp4")
    _render_cta_card(card_title, card_subtitle, badge_text, png_path)

    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-t", f"{dur:.3f}", "-i", png_path,
        "-i", ares["audio_path"],
        "-vf", "scale=1920:1080,fps=30,format=yuv420p",
        "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-c:a", "aac", "-ar", "24000", "-ac", "1", "-b:a", "128k",
        "-shortest", mp4_path,
    ]
    subprocess.run(cmd, check=True)
    return mp4_path


def build_channel_intro_sting(
    channel_name: str,
    tagline: str,
    work_dir: str,
    db_path: str,
    avatar_path: str = "",
) -> str:
    """Generates an animated ~2.6s branded channel intro sting (1920x1080@30fps) from the channel logo."""
    os.makedirs(work_dir, exist_ok=True)
    init_registry(db_path=db_path)
    shot_id = "channel_intro_sting"
    conn = get_db_connection(db_path)
    conn.execute("INSERT OR IGNORE INTO chapters (id, series, number, source_hash) VALUES ('cta_ch', 'CTA', 0, 'cta')")
    row = conn.execute("SELECT COALESCE(MAX(idx), 0) + 1 FROM shots WHERE chapter_id = 'cta_ch'").fetchone()
    next_idx = int(row[0]) if row else 1
    conn.execute("INSERT OR IGNORE INTO shots (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h) VALUES (?, 'cta_ch', ?, 0, 0, 1920, 1080)", (shot_id, next_idx))
    conn.commit()
    conn.close()

    synth = AudioSynthesizer(db_path=db_path, output_dir=os.path.join(work_dir, "audio"))
    ares = synth.synthesize_line(shot_id=shot_id, text=f"Welcome to {channel_name}.", force_narrator=True, pad_s=0.18)
    dur = max(2.4, min(3.2, float(ares["shot_duration_s"])))
    fps = 30
    total_frames = max(1, int(round(dur * fps)))

    mp4_path = os.path.join(work_dir, f"{shot_id}.mp4")

    # Pre-build deep purple-noir radial glow background (1920x1080)
    W, H = 1920, 1080
    yy, xx = np.mgrid[0:H, 0:W]
    dist = np.sqrt(((xx - W / 2.0) / 760.0) ** 2 + ((yy - H / 2.0) / 520.0) ** 2)
    glow = np.clip(1.0 - dist, 0.0, 1.0) ** 1.8
    bg_arr = np.zeros((H, W, 3), dtype=np.uint8)
    bg_arr[:, :, 0] = np.clip(8 + glow * 52, 0, 255).astype(np.uint8)
    bg_arr[:, :, 1] = np.clip(4 + glow * 14, 0, 255).astype(np.uint8)
    bg_arr[:, :, 2] = np.clip(16 + glow * 92, 0, 255).astype(np.uint8)
    base_bg = Image.fromarray(bg_arr, mode="RGB")

    # Prepare circular logo + ambient blurred halo if avatar exists
    logo_rgba = None
    if avatar_path and os.path.exists(avatar_path):
        raw = Image.open(avatar_path).convert("RGBA").resize((720, 720), Image.Resampling.LANCZOS)
        # Ambient purple aura behind logo
        aura = raw.resize((1040, 1040), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(55))
        aura = ImageEnhance.Brightness(aura).enhance(0.55)
        base_bg.paste(aura.convert("RGB"), ((W - 1040) // 2, (H - 1040) // 2 - 30))

        # Circular mask for crisp emblem + subtle outer neon rim
        mask = Image.new("L", (720, 720), 0)
        ImageDraw.Draw(mask).ellipse((4, 4, 716, 716), fill=255)
        logo_rgba = Image.new("RGBA", (720, 720), (0, 0, 0, 0))
        logo_rgba.paste(raw, (0, 0), mask)
        ImageDraw.Draw(logo_rgba).ellipse((4, 4, 716, 716), outline=(210, 90, 255, 255), width=6)

    try:
        f_title = ImageFont.truetype(FONT_BOLD, 76)
        f_sub = ImageFont.truetype(FONT_BOLD, 34)
    except Exception:
        f_title = f_sub = ImageFont.load_default()

    # Pre-render tagline layer
    tag_text = tagline.upper()
    tag_layer = Image.new("RGBA", (W, 90), (0, 0, 0, 0))
    tdraw = ImageDraw.Draw(tag_layer)
    sb = tdraw.textbbox((0, 0), tag_text, font=f_sub)
    tw = sb[2] - sb[0]
    tdraw.text(((W - tw) // 2, 18), tag_text, font=f_sub, fill=(235, 215, 255, 255))

    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
        "-i", ares["audio_path"],
        "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p",
        "-af", "apad", "-t", f"{dur:.3f}",
        "-c:a", "aac", "-ar", "24000", "-ac", "1", "-b:a", "128k",
        mp4_path,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for fidx in range(total_frames):
            t = fidx / float(fps)
            p = fidx / float(max(1, total_frames - 1))

            # Ease-out cubic entrance scale (0.76 -> 1.05)
            ease = 1.0 - (1.0 - min(1.0, t / 0.55)) ** 3
            scale = 0.76 + 0.24 * ease + 0.05 * p

            # Fade in (0..0.3s) and fade out (last 0.28s)
            alpha_global = 1.0
            if t < 0.30:
                alpha_global = t / 0.30
            elif t > dur - 0.28:
                alpha_global = max(0.0, (dur - t) / 0.28)

            frame = base_bg.copy().convert("RGBA")
            fdraw = ImageDraw.Draw(frame)

            # Subtle rotating energy ring behind emblem
            cx, cy = W // 2, H // 2 - 35
            ring_r = int(380 * scale)
            angle_deg = (t * 95.0) % 360.0
            fdraw.arc(
                [cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r],
                start=angle_deg, end=angle_deg + 110,
                fill=(190, 95, 255, int(190 * alpha_global)), width=5,
            )
            fdraw.arc(
                [cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r],
                start=angle_deg + 180, end=angle_deg + 290,
                fill=(255, 200, 75, int(160 * alpha_global)), width=4,
            )

            if logo_rgba is not None:
                sz = int(680 * scale)
                scaled_logo = logo_rgba.resize((sz, sz), Image.Resampling.BILINEAR)
                # Diagonal glossy light sheen sweep between t=0.45s and t=1.25s
                if 0.45 <= t <= 1.25:
                    sp = (t - 0.45) / 0.80
                    sheen = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
                    sdraw = ImageDraw.Draw(sheen)
                    sx = int(-sz * 0.3 + sp * sz * 1.6)
                    sdraw.polygon([(sx, 0), (sx + 90, 0), (sx - 90, sz), (sx - 180, sz)], fill=(255, 255, 255, 70))
                    scaled_logo = Image.alpha_composite(scaled_logo, sheen)
                frame.paste(scaled_logo, (cx - sz // 2, cy - sz // 2), scaled_logo)
            else:
                tb = fdraw.textbbox((0, 0), channel_name.upper(), font=f_title)
                fdraw.text(((W - (tb[2] - tb[0])) // 2, cy - 40), channel_name.upper(), font=f_title, fill=(255, 215, 0, 255))

            # Tagline fades in after 0.35s
            if t >= 0.30:
                tag_alpha = min(1.0, (t - 0.30) / 0.35) * alpha_global
                tl = tag_layer.copy()
                r, g, b, a = tl.split()
                a = a.point(lambda v: int(v * tag_alpha))
                tl = Image.merge("RGBA", (r, g, b, a))
                frame.paste(tl, (0, 885), tl)

            rgb = frame.convert("RGB")
            if alpha_global < 0.999:
                rgb = ImageEnhance.Brightness(rgb).enhance(alpha_global)
            proc.stdin.write(rgb.tobytes())
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg intro sting failed with exit code {rc}")
    finally:
        if proc.poll() is None:
            proc.kill()

    return mp4_path


def build_dynamic_hook_sequence(
    scenes: list,
    work_dir: str,
    db_path: str,
) -> list:
    """
    Generates a multi-scene ~15-20s cold-open hook (1920x1080@30fps, NO top-left badge).
    Each item in `scenes` is a tuple (image_path, narration_sentence).
    Uses Virtual Camera motion so the visual scene changes every ~3-4 seconds.
    """
    from agents.virtual_camera import render_shot_clip

    os.makedirs(work_dir, exist_ok=True)
    init_registry(db_path=db_path)
    conn = get_db_connection(db_path)
    conn.execute("INSERT OR IGNORE INTO chapters (id, series, number, source_hash) VALUES ('cta_ch', 'CTA', 0, 'cta')")
    row = conn.execute("SELECT COALESCE(MAX(idx), 0) + 1 FROM shots WHERE chapter_id = 'cta_ch'").fetchone()
    next_idx = int(row[0]) if row else 1
    conn.commit()
    conn.close()

    synth = AudioSynthesizer(db_path=db_path, output_dir=os.path.join(work_dir, "audio"))
    clip_paths = []
    for i, (img_path, text) in enumerate(scenes, start=1):
        shot_id = f"hook_scene_{i:02d}"
        conn = get_db_connection(db_path)
        conn.execute(
            "INSERT OR IGNORE INTO shots (id, chapter_id, idx, crop_x, crop_y, crop_w, crop_h) VALUES (?, 'cta_ch', ?, 0, 0, 1920, 1080)",
            (shot_id, next_idx + i - 1),
        )
        conn.commit()
        conn.close()

        ares = synth.synthesize_line(shot_id=shot_id, text=text, force_narrator=True, pad_s=0.10)
        dur = max(2.2, float(ares["shot_duration_s"]))
        out_mp4 = os.path.join(work_dir, f"{shot_id}.mp4")
        render_shot_clip(
            image_path=img_path,
            audio_path=ares["audio_path"],
            out_video_path=out_mp4,
            duration_s=dur,
            out_w=1920,
            out_h=1080,
            fps=30,
            overlays=None,
        )
        clip_paths.append(out_mp4)
    return clip_paths


def build_story_outline_hook(
    shot_id: str,
    narration: str,
    hook_title: str,
    bg_image_path: str,
    work_dir: str,
    db_path: str,
) -> str:
    """Backward-compatible single-image hook (no top-left badge)."""
    return build_dynamic_hook_sequence([(bg_image_path, narration)], work_dir, db_path)[0]


def overlay_nonblocking_midroll(
    chapter_mp4: str,
    lower_third_mov: str,
    out_mp4: str,
    start_s: float = 2.0,
) -> None:
    """Overlays a 4-second non-blocking subscribe lower-third onto a chapter clip."""
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", chapter_mp4,
        "-itsoffset", str(start_s),
        "-i", lower_third_mov,
        "-filter_complex",
        f"[0:v][1:v]overlay=x=60:y=H-h-60:enable='between(t,{start_s},{start_s + 4.0})':eof_action=pass[vout]",
        "-map", "[vout]", "-map", "0:a",
        "-c:v", "libx264", "-crf", "18", "-preset", "medium",
        "-c:a", "copy",
        out_mp4,
    ]
    subprocess.run(cmd, check=True)
