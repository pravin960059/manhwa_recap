"""
AGENT 6: Thumbnail Generator
- Finds the panel with highest emotion intensity
- Applies contrast/saturation boost
- Adds high-impact text overlay
"""
import os
import json
import cv2
import numpy as np
from PIL import Image, ImageEnhance, ImageDraw, ImageFont

def generate_thumbnail(script_json: str, ocr_json: str, panels_dir: str, output_path: str):
    print("[AGENT 6] Starting Thumbnail Generation...")
    
    with open(ocr_json, "r", encoding="utf-8") as f:
        ocr_data = json.load(f)
        
    # Find the best thumbnail candidate
    best_panel = None
    highest_score = -1
    
    for panel in ocr_data:
        score = panel.get("emotion_intensity", 0)
        if panel.get("is_key_moment"):
            score += 5 # Bonus for key moments
            
        if score > highest_score:
            highest_score = score
            best_panel = panel
            
    if not best_panel:
        print("[AGENT 6] No suitable panels found. Using fallback.")
        best_panel = ocr_data[0] if ocr_data else {"panel_id": 1}
        
    panel_id = best_panel.get("panel_id", 1)
    panel_path = os.path.join(panels_dir, f"panel_{panel_id:04d}.png")
    
    if not os.path.exists(panel_path):
        print(f"[AGENT 6] ERROR: Missing thumbnail candidate {panel_path}")
        return
        
    # 1. Load and Resize to 1920x1080 (16:9)
    img = Image.open(panel_path).convert("RGB")
    
    # Calculate crop/resize to fit 16:9 nicely
    target_ratio = 16 / 9
    img_ratio = img.width / img.height
    
    if img_ratio > target_ratio:
        # Image is wider, crop width
        new_width = int(target_ratio * img.height)
        offset = (img.width - new_width) // 2
        img = img.crop((offset, 0, offset + new_width, img.height))
    else:
        # Image is taller, crop height
        new_height = int(img.width / target_ratio)
        # Assuming faces/action are mostly in upper half, bias crop upwards
        offset = int((img.height - new_height) * 0.3) 
        img = img.crop((0, offset, img.width, offset + new_height))
        
    img = img.resize((1920, 1080), Image.Resampling.LANCZOS)
    
    # 2. Enhance (YouTube CTR style)
    # Saturation boost
    enhancer = ImageEnhance.Color(img)
    img = enhancer.enhance(1.4)
    # Contrast boost
    enhancer = ImageEnhance.Contrast(img)
    img = enhancer.enhance(1.2)
    # Sharpness
    enhancer = ImageEnhance.Sharpness(img)
    img = enhancer.enhance(1.5)
    
    # 3. Add text overlay
    draw = ImageDraw.Draw(img)
    text = best_panel.get("emotion_type", "EPIC").upper() + "!"
    
    # Try to load a bold font, fallback to default
    try:
        font = ImageFont.truetype("arialbd.ttf", 150)
    except:
        font = ImageFont.load_default()
        
    # Text shadow/stroke
    x, y = 100, 800
    shadow_color = (0, 0, 0)
    stroke_width = 5
    for dx in range(-stroke_width, stroke_width+1):
        for dy in range(-stroke_width, stroke_width+1):
            draw.text((x+dx, y+dy), text, font=font, fill=shadow_color)
            
    # Main text
    draw.text((x, y), text, font=font, fill=(255, 255, 0)) # Yellow text
    
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    img.save(output_path, quality=95)
    print(f"[AGENT 6] Saved optimized thumbnail to {output_path}")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--ocr", required=True)
    parser.add_argument("--panels-dir", required=True)
    parser.add_argument("--out-thumb", required=True)
    args = parser.parse_args()
    generate_thumbnail(args.script, args.ocr, args.panels_dir, args.out_thumb)
