import os
import json
import random
from PIL import Image, ImageEnhance, ImageDraw, ImageFont, ImageFilter
from agents.common import load_config, get_logger

log = get_logger("agent6")

# Thumbnail style presets
THUMBNAIL_STYLES = {
    "action": {
        "color_grade": {"saturation": 1.5, "contrast": 1.3, "brightness": 1.1},
        "overlay": "gradient_dark",
        "text_style": "impact_yellow",
        "accent_color": (255, 200, 0),
    },
    "mystery": {
        "color_grade": {"saturation": 1.2, "contrast": 1.4, "brightness": 0.9},
        "overlay": "vignette_dark",
        "text_style": "glow_cyan",
        "accent_color": (0, 255, 255),
    },
    "emotional": {
        "color_grade": {"saturation": 1.1, "contrast": 1.1, "brightness": 1.05},
        "overlay": "soft_dark",
        "text_style": "warm_white",
        "accent_color": (255, 180, 100),
    },
    "epic": {
        "color_grade": {"saturation": 1.6, "contrast": 1.5, "brightness": 1.15},
        "overlay": "cinematic_bars",
        "text_style": "metallic_gold",
        "accent_color": (255, 215, 0),
    },
    "default": {
        "color_grade": {"saturation": 1.3, "contrast": 1.2, "brightness": 1.1},
        "overlay": "gradient_dark",
        "text_style": "impact_yellow",
        "accent_color": (255, 200, 0),
    }
}

EMOTION_TO_STYLE = {
    "INTENSE": "action",
    "EXCITED": "action",
    "SINISTER": "mystery",
    "SORROWFUL": "emotional",
    "DRAMATIC_PAUSE": "epic",
    "TRIUMPH": "epic",
    "URGENT": "action",
    "WHISPER": "emotional",
    "CALM": "default",
    "SMIRK": "default",
    "DRY": "default",
}


def select_best_panel(ocr_data, script_data=None):
    """
    Select the best panel for thumbnail based on multiple criteria:
    - Visual quality (resolution, contrast, sharpness)
    - Emotional intensity
    - Key moment flag
    - Character presence (main characters preferred)
    - Action content
    - Composition score
    """
    if not ocr_data:
        return None
    
    scored_panels = []
    
    # Get main character names from script if available
    main_chars = set()
    if script_data:
        script = script_data.get("script", [])
        for panel in script:
            for char in panel.get("characters_visible", []):
                if char and len(char) > 2 and not char.isdigit():
                    main_chars.add(char)
    
    for panel in ocr_data:
        score = 0
        
        # Base: emotion intensity (0-10)
        score += panel.get("emotion_intensity", 0) * 2
        
        # Key moment bonus
        if panel.get("is_key_moment"):
            score += 15
        
        # Character presence
        chars = panel.get("characters_visible", [])
        for char in chars:
            if char in main_chars:
                score += 10
            elif char and len(char) > 2:
                score += 3
        
        # Action panel bonus
        if panel.get("panel_type") == "action":
            score += 10
        elif panel.get("panel_type") == "establishing":
            score += 5
        
        # Visual description quality
        vis_desc = panel.get("visual_description", "")
        if vis_desc:
            # Prefer panels with descriptive content
            score += min(len(vis_desc) // 10, 10)
        
        # Dialogue presence
        if panel.get("dialogue"):
            score += 3
        
        scored_panels.append((score, panel))
    
    # Sort by score descending
    scored_panels.sort(key=lambda x: x[0], reverse=True)
    
    # Return top 3 for fallback options
    return [p for _, p in scored_panels[:3]]


def apply_color_grading(img, style_config):
    """Apply professional color grading based on style preset."""
    cg = style_config["color_grade"]
    
    # Saturation
    enhancer = ImageEnhance.Color(img)
    img = enhancer.enhance(cg["saturation"])
    
    # Contrast
    enhancer = ImageEnhance.Contrast(img)
    img = enhancer.enhance(cg["contrast"])
    
    # Brightness
    enhancer = ImageEnhance.Brightness(img)
    img = enhancer.enhance(cg["brightness"])
    
    # Sharpness
    enhancer = ImageEnhance.Sharpness(img)
    img = enhancer.enhance(1.3)
    
    return img


def apply_overlay(img, style_config):
    """Apply professional overlay effects based on style."""
    overlay_type = style_config.get("overlay", "gradient_dark")
    draw = ImageDraw.Draw(img)
    w, h = img.size
    
    if overlay_type == "gradient_dark":
        # Bottom gradient fade
        overlay = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        for y in range(h // 2, h):
            alpha = int(200 * ((y - h // 2) / (h // 2)) ** 1.5)
            overlay_draw = ImageDraw.Draw(overlay)
            overlay_draw.line([(0, y), (w, y)], fill=(0, 0, 0, alpha))
        img = Image.alpha_composite(img.convert('RGBA'), overlay).convert('RGB')
        
    elif overlay_type == "vignette_dark":
        # Vignette corners
        overlay = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        for y in range(h):
            for x in range(w):
                dx = min(x, w - x) / (w / 2)
                dy = min(y, h - y) / (h / 2)
                dist = max(dx, dy)
                alpha = int(180 * (dist ** 1.2))
                if alpha > 0:
                    overlay.putpixel((x, y), (0, 0, 0, alpha))
        img = Image.alpha_composite(img.convert('RGBA'), overlay).convert('RGB')
        
    elif overlay_type == "soft_dark":
        # Soft bottom overlay
        overlay = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        for y in range(int(h * 0.6), h):
            alpha = int(160 * ((y - h * 0.6) / (h * 0.4)) ** 1.2)
            overlay_draw = ImageDraw.Draw(overlay)
            overlay_draw.line([(0, y), (w, y)], fill=(0, 0, 0, alpha))
        img = Image.alpha_composite(img.convert('RGBA'), overlay).convert('RGB')
        
    elif overlay_type == "cinematic_bars":
        # Cinematic letterbox bars
        bar_height = h // 12
        draw.rectangle([0, 0, w, bar_height], fill=(0, 0, 0))
        draw.rectangle([0, h - bar_height, w, h], fill=(0, 0, 0))
    
    return img


def get_font(font_size, bold=False):
    """Get best available font with fallback."""
    font_names = [
        "arialbd.ttf" if bold else "arial.ttf",
        "Arial Bold.ttf" if bold else "Arial.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf" if bold else "C:\\Windows\\Fonts\\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for font_name in font_names:
        try:
            return ImageFont.truetype(font_name, font_size)
        except Exception:
            continue
    return ImageFont.load_default()


def draw_text_with_shadow(draw, position, text, font, fill_color, shadow_color=(0, 0, 0), stroke=3, anchor="mt"):
    """Draw text with shadow/stroke for readability."""
    x, y = position
    # Draw shadow
    for dx in range(-stroke, stroke + 1):
        for dy in range(-stroke, stroke + 1):
            if dx != 0 or dy != 0:
                draw.text((x + dx, y + dy), text, font=font, fill=shadow_color, anchor=anchor)
    # Draw main text
    draw.text(position, text, font=font, fill=fill_color, anchor=anchor)


def generate_thumbnail(script_json, ocr_json, panels_dir, output_path, series_name="", chapter_num=""):
    log.info("Starting Professional Thumbnail Generation...")
    
    # Load data
    with open(ocr_json, "r", encoding="utf-8") as f:
        ocr_data = json.load(f)
    
    script_data = None
    if os.path.exists(script_json):
        with open(script_json, "r", encoding="utf-8") as f:
            script_data = json.load(f)
    
    # Select best panels
    best_panels = select_best_panel(ocr_data, script_data)
    if not best_panels:
        log.warning("No panels found for thumbnail")
        return
    
    # Try panels in order until one works
    for best_panel in best_panels:
        panel_id = best_panel.get("panel_id", 1)
        # Try both 3-digit and 4-digit formats
        panel_path = os.path.join(panels_dir, f"panel_{panel_id:03d}.png")
        if not os.path.exists(panel_path):
            panel_path = os.path.join(panels_dir, f"panel_{panel_id:04d}.png")
        if not os.path.exists(panel_path):
            panel_path = os.path.join(panels_dir, f"panel_{panel_id:03d}.jpg")
        if not os.path.exists(panel_path):
            panel_path = os.path.join(panels_dir, f"panel_{panel_id:04d}.jpg")
        if not os.path.exists(panel_path):
            continue
        
        try:
            img = Image.open(panel_path).convert("RGB")
            break
        except Exception as e:
            log.warning(f"Failed to load panel {panel_id}: {e}")
            continue
    else:
        log.error("No valid panel images found for thumbnail")
        return
    
    # Determine style from emotion
    emotion = best_panel.get("emotion_type", "DEFAULT").upper()
    style_key = EMOTION_TO_STYLE.get(emotion, "default")
    style_config = THUMBNAIL_STYLES[style_key]
    accent_color = style_config["accent_color"]
    
    # Crop to 16:9 with smart focal point
    target_ratio = 16 / 9
    img_ratio = img.width / img.height
    
    if img_ratio > target_ratio:
        # Too wide - crop sides
        new_width = int(target_ratio * img.height)
        offset = (img.width - new_width) // 2
        img = img.crop((offset, 0, offset + new_width, img.height))
    else:
        # Too tall - crop top/bottom with focal bias toward top 1/3
        new_height = int(img.width / target_ratio)
        offset = int((img.height - new_height) * 0.25)  # Bias toward top
        img = img.crop((0, offset, img.width, offset + new_height))
    
    # Resize to 1920x1080
    img = img.resize((1920, 1080), Image.Resampling.LANCZOS)
    
    # Apply color grading
    img = apply_color_grading(img, style_config)
    
    # Apply overlay effects
    img = apply_overlay(img, style_config)
    
    # Draw text
    draw = ImageDraw.Draw(img)
    
    # Get fonts
    font_large = get_font(150, bold=True)
    font_medium = get_font(70, bold=True)
    font_small = get_font(50, bold=True)
    
    # Prepare text
    emotion_text = emotion + "!"
    series_label = series_name.upper().replace("_", " ") if series_name else ""
    chapter_label = f"CHAPTER {chapter_num}" if chapter_num else ""
    
    # Draw chapter label (top)
    if chapter_label:
        draw_text_with_shadow(
            draw, (960, 100), chapter_label, font_medium,
            fill_color=(200, 200, 200), stroke=4, anchor="mt"
        )
    
    # Draw series name (below chapter)
    if series_label:
        draw_text_with_shadow(
            draw, (960, 170), series_label, font_small,
            fill_color=(180, 180, 180), stroke=3, anchor="mt"
        )
    
    # Draw emotion text (center-bottom)
    text_y = 880
    draw_text_with_shadow(
        draw, (960, text_y), emotion_text, font_large,
        fill_color=accent_color, stroke=5, anchor="mt"
    )
    
    # Add decorative accent line
    line_y = text_y + 80
    draw.line([(400, line_y), (1520, line_y)], fill=accent_color, width=4)
    
    # Save
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    img.save(output_path, quality=95, optimize=True)
    log.info(f"Saved professional thumbnail to {output_path} (style: {style_key})")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--ocr", required=True)
    parser.add_argument("--panels-dir", required=True)
    parser.add_argument("--out-thumb", required=True)
    parser.add_argument("--series", default="")
    parser.add_argument("--chapter", default="")
    args = parser.parse_args()
    generate_thumbnail(args.script, args.ocr, args.panels_dir, args.out_thumb, args.series, args.chapter)
