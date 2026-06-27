"""
AGENT 6: Thumbnail Generator (GPU-Accelerated)
- Finds the panel with highest emotion intensity
- GPU-accelerated resize, saturation/contrast/sharpness enhancement
- Adds high-impact text overlay
"""
import os
import json
import numpy as np
from PIL import Image, ImageDraw, ImageFont


def generate_thumbnail(script_json: str, ocr_json: str, panels_dir: str, output_path: str):
    print("[AGENT 6] Starting GPU-Accelerated Thumbnail Generation...")
    
    with open(ocr_json, "r", encoding="utf-8") as f:
        ocr_data = json.load(f)
        
    # Find the best thumbnail candidate - YouTube best practices:
    # - Character face with strong expression (shock, anger, determination)
    # - High contrast, saturated colors
    # - Red/black/gold palette for maximum CTR
    # - Minimal text overlay (chapter badge only)
    best_panel = None
    highest_score = -1
    
    for panel in ocr_data:
        score = panel.get("emotion_intensity", 0)
        if panel.get("is_key_moment"):
            score += 5
        # Bonus for face-centric panels (detected via emotion)
        if panel.get("emotion_type") in ["SHOCK", "RAGE", "DETERMINATION", "FEAR"]:
            score += 3
        # Bonus for high intensity
        if panel.get("emotion_intensity", 0) >= 8:
            score += 2
            
        if score > highest_score:
            highest_score = score
            best_panel = panel
            
    if not best_panel:
        print("[AGENT 6] No suitable panels found. Using fallback.")
        best_panel = ocr_data[0] if ocr_data else {"panel_id": 1}
        
    panel_id = best_panel.get("panel_id", 1)
    panel_path = os.path.join(panels_dir, f"panel_{panel_id:04d}.png")
    
    if not os.path.exists(panel_path):
        # Fallback to jpg
        panel_path = os.path.join(panels_dir, f"panel_{panel_id:04d}.jpg")
    if not os.path.exists(panel_path):
        print(f"[AGENT 6] ERROR: Missing thumbnail candidate {panel_path}")
        return
    
    # GPU-accelerated image processing
    try:
        import torch
        from torchvision.transforms import functional as TF
        
        device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
        print(f"[AGENT 6] Processing thumbnail on {device}")
        
        img = Image.open(panel_path).convert("RGB")
        tensor = TF.to_tensor(img).to(device)  # (3, H, W) float32 [0, 1]
        
        # 1. Crop to 16:9 on GPU
        target_ratio = 16 / 9
        _, h, w = tensor.shape
        img_ratio = w / h
        
        if img_ratio > target_ratio:
            new_width = int(target_ratio * h)
            offset = (w - new_width) // 2
            tensor = tensor[:, :, offset:offset + new_width]
        else:
            new_height = int(w / target_ratio)
            offset = int((h - new_height) * 0.3)  # Bias upward for faces
            tensor = tensor[:, offset:offset + new_height, :]
        
        # 2. Resize to 1920x1080 on GPU (BICUBIC with antialias)
        tensor = TF.resize(tensor, [1080, 1920],
                          interpolation=TF.InterpolationMode.BICUBIC, antialias=True)
        
        # 3. Saturation boost (1.4x) on GPU
        # Convert to HSV-like adjustment: increase color channels distance from gray
        gray = tensor.mean(dim=0, keepdim=True)  # (1, H, W)
        tensor = gray + (tensor - gray) * 1.4
        
        # 4. Contrast boost (1.2x) on GPU
        mean_val = tensor.mean()
        tensor = mean_val + (tensor - mean_val) * 1.2
        
        # 5. Sharpness boost on GPU (unsharp mask)
        blurred = TF.gaussian_blur(tensor, kernel_size=[5, 5], sigma=[1.0, 1.0])
        tensor = tensor + (tensor - blurred) * 0.5  # Sharpen
        
        # Clamp and convert back to PIL for text overlay
        tensor = tensor.clamp(0, 1)
        img = TF.to_pil_image(tensor.cpu())
        
        if device.type == 'cuda':
            torch.cuda.empty_cache()
            
    except ImportError:
        # Fallback to PIL if PyTorch not available
        print("[AGENT 6] PyTorch not available, using PIL fallback")
        from PIL import ImageEnhance
        
        img = Image.open(panel_path).convert("RGB")
        
        target_ratio = 16 / 9
        img_ratio = img.width / img.height
        
        if img_ratio > target_ratio:
            new_width = int(target_ratio * img.height)
            offset = (img.width - new_width) // 2
            img = img.crop((offset, 0, offset + new_width, img.height))
        else:
            new_height = int(img.width / target_ratio)
            offset = int((img.height - new_height) * 0.3)
            img = img.crop((0, offset, img.width, offset + new_height))
            
        img = img.resize((1920, 1080), Image.Resampling.LANCZOS)
        
        enhancer = ImageEnhance.Color(img)
        img = enhancer.enhance(1.4)
        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(1.2)
        enhancer = ImageEnhance.Sharpness(img)
        img = enhancer.enhance(1.5)
    
    # 6. Add text overlay - YouTube best practices:
    # - Chapter badge only (not full title)
    # - Bold, high-contrast colors (yellow/red on dark)
    # - Bottom-right or top-left placement (avoids timestamp/title overlay)
    # - Stroke/shadow for readability
    draw = ImageDraw.Draw(img)
    text = f"Ch. {panel_id}"
    
    # Try to load a bold font, fallback to default
    try:
        font = ImageFont.truetype("arialbd.ttf", 80)
    except Exception:
        try:
            font = ImageFont.truetype("arial.ttf", 80)
        except Exception:
            font = ImageFont.load_default()
        
    # Position: bottom-right corner (avoids YouTube timestamp overlap)
    x, y = 1500, 900
    shadow_color = (0, 0, 0)
    stroke_width = 6
    for dx in range(-stroke_width, stroke_width+1):
        for dy in range(-stroke_width, stroke_width+1):
            draw.text((x+dx, y+dy), text, font=font, fill=shadow_color)
            
    # Main text (bright yellow for maximum CTR)
    draw.text((x, y), text, font=font, fill=(255, 255, 0))
    
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    img.save(output_path, quality=95)
    print(f"[AGENT 6] Saved GPU-enhanced thumbnail to {output_path}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--ocr", required=True)
    parser.add_argument("--panels-dir", required=True)
    parser.add_argument("--out-thumb", required=True)
    args = parser.parse_args()
    generate_thumbnail(args.script, args.ocr, args.panels_dir, args.out_thumb)
