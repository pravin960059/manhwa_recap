"""
AGENT 1: OCR / Panel Extractor - v2
- Two-stage panel detection: OpenCV contours -> YOLO fallback
- Speech bubble segmentation (RapidOCR)
- Visual + Emotion Description via VLM (with tenacity retries)
- Output: ocr_raw.json
"""
import os
import sys
import json
import base64
import glob
import threading
import time
import re
import cv2
import numpy as np
from pathlib import Path
from tqdm import tqdm
from concurrent.futures import ThreadPoolExecutor, as_completed
from openai import OpenAI
from ultralytics import YOLO
from rapidocr_onnxruntime import RapidOCR
from tenacity import retry, wait_exponential, stop_after_attempt

from agents.common import load_config, get_workspace_dir, get_api_key

_yolo_model = None

def get_yolo_model():
    global _yolo_model
    if _yolo_model is None:
        _yolo_model = YOLO("leoxs22/manga-panel-detector-yolo26n")
    return _yolo_model


class RateLimiter:
    def __init__(self, requests_per_minute):
        self.delay = 60.0 / requests_per_minute
        self.lock = threading.Lock()
        self.last_call = 0.0

    def wait(self):
        with self.lock:
            now = time.time()
            elapsed = now - self.last_call
            if elapsed < self.delay:
                time.sleep(self.delay - elapsed)
            self.last_call = time.time()


def extract_panels_cv2(image_path: str, output_dir: str, start_index: int) -> list:
    """Stage 1: Contour Analysis"""
    img = cv2.imread(image_path)
    if img is None: return []
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, thresh = cv2.threshold(gray, 240, 255, cv2.THRESH_BINARY_INV)
    contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    
    panels = []
    min_area = (img.shape[0] * img.shape[1]) * 0.01
    
    bounding_boxes = []
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area > min_area:
            x, y, w, h = cv2.boundingRect(cnt)
            bounding_boxes.append((x, y, w, h))
            
    # Sort top-to-bottom, left-to-right
    bounding_boxes.sort(key=lambda b: (b[1] // 100, b[0]))
    
    panel_paths = []
    for idx, (x, y, w, h) in enumerate(bounding_boxes):
        panel = img[y:y+h, x:x+w]
        filename = os.path.join(output_dir, f"panel_{start_index + idx:04d}.png")
        cv2.imwrite(filename, panel)
        panel_paths.append({
            "path": filename,
            "bbox": [x, y, x+w, y+h],
            "type": "standard"
        })
    return panel_paths


def extract_panels_yolo(image_path: str, output_dir: str, start_index: int) -> list:
    """Stage 2: YOLO fallback"""
    model = get_yolo_model()
    results = model(image_path, verbose=False)
    img = cv2.imread(image_path)
    if img is None: return []
    
    boxes = results[0].boxes.xyxy.cpu().numpy()
    # Sort top-to-bottom
    boxes = sorted(boxes, key=lambda b: b[1])
    
    panel_paths = []
    for idx, box in enumerate(boxes):
        x1, y1, x2, y2 = map(int, box)
        panel = img[y1:y2, x1:x2]
        filename = os.path.join(output_dir, f"panel_{start_index + idx:04d}.png")
        cv2.imwrite(filename, panel)
        panel_paths.append({
            "path": filename,
            "bbox": [x1, y1, x2, y2],
            "type": "yolo_extracted"
        })
    return panel_paths


def get_panels(image_path: str, output_dir: str, start_index: int) -> list:
    # Try OpenCV first
    panels = extract_panels_cv2(image_path, output_dir, start_index)
    if len(panels) <= 1:
        # Fallback to YOLO if 0 or 1 panel found (complex layout)
        try:
            panels = extract_panels_yolo(image_path, output_dir, start_index)
        except Exception as e:
            print(f"[AGENT 1] YOLO fallback failed: {e}. Slicing raw image into chunks.")
            img = cv2.imread(image_path)
            h, w = img.shape[:2]
            panels = []
            chunk_h = 2000
            for i in range(0, h, chunk_h):
                chunk = img[i:i+chunk_h, 0:w]
                filename = os.path.join(output_dir, f"panel_{start_index + len(panels):04d}.png")
                cv2.imwrite(filename, chunk)
                panels.append({"path": filename, "bbox": [0, i, w, min(i+chunk_h, h)], "type": "sliced_splash"})
    
    if len(panels) == 1:
        panels[0]["type"] = "splash"
        
    final_panels = []
    for p in panels:
        x1, y1, x2, y2 = p["bbox"]
        panel_height = y2 - y1
        # Only slice if panel is taller than 2000px AND it's not already a sliced splash
        if panel_height > 2000 and p.get("type") != "sliced_splash":
            img = cv2.imread(p["path"])
            if img is not None:
                h, w = img.shape[:2]
                chunk_h = 2000
                for i in range(0, h, chunk_h):
                    chunk = img[i:i+chunk_h, 0:w]
                    filename = os.path.join(output_dir, f"panel_{start_index + len(final_panels):04d}.png")
                    cv2.imwrite(filename, chunk)
                    final_panels.append({"path": filename, "bbox": [x1, y1 + i, x2, min(y1 + i + chunk_h, y2)], "type": "sliced_panel"})
                # Remove original tall panel after slicing
                try: os.remove(p["path"])
                except: pass
        else:
            # Keep panel as-is (normal size or already sliced)
            final_panels.append(p)
            
    return final_panels

@retry(wait=wait_exponential(min=1, max=10), stop=stop_after_attempt(3))
def call_vlm_with_retry(client, model_name, prompt, base64_image):
    response = client.chat.completions.create(
        model=model_name,
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}}
            ]
        }],
        max_tokens=512, temperature=0.2, timeout=60.0
    )
    return response


def describe_image_with_vlm(image_path: str, config: dict, rate_limiter) -> dict:
    api_key = get_api_key(config)
    model_name = config.get("nim_vlm_model", "meta/llama-3.2-11b-vision-instruct")
    if not api_key:
        print(f"[VLM] No API key found, skipping VLM for {image_path}")
        return {}
    
    from io import BytesIO
    from PIL import Image
    try:
        img = Image.open(image_path).convert("RGB")
        buffered = BytesIO()
        img.save(buffered, format="JPEG", quality=85)
        base64_image = base64.b64encode(buffered.getvalue()).decode("utf-8")
    except Exception as e:
        print(f"[VLM] Image encoding failed for {image_path}: {e}")
        return {}

    base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
    client = OpenAI(base_url=base_url, api_key=api_key)
    
    prompt = (
        "Analyze this manhwa panel and return ONLY a valid JSON object. Do NOT wrap in markdown.\n"
        "{\n"
        "  \"visual_description\": \"<Brief 1 sentence description of actions/characters>\",\n"
        "  \"emotion_intensity\": <1-10>,\n"
        "  \"emotion_type\": \"<tension|battle|tender|suspense|triumph|neutral>\",\n"
        "  \"panel_type\": \"<action|dialogue|establishing|reaction>\",\n"
        "  \"characters_visible\": [\"<Name>\"],\n"
        "  \"is_key_moment\": <true|false>\n"
        "}"
    )
    
    try:
        rate_limiter.wait()
        response = call_vlm_with_retry(client, model_name, prompt, base64_image)
        text = response.choices[0].message.content.strip()
        text = text.replace("```json", "").replace("```", "").strip()
        return json.loads(text)
    except Exception as e:
        print(f"[VLM] All attempts failed for {image_path}: {e}")

    return {
        "visual_description": "Failed to analyze panel",
        "emotion_intensity": 5,
        "emotion_type": "neutral",
        "panel_type": "dialogue",
        "characters_visible": [],
        "is_key_moment": False
    }


COVER_POSTER_KEYWORDS = [
    "cover", "poster", "title page", "volume cover", "chapter cover",
    "table of contents", "title page", "colored cover"
]

PROMO_FILTER_KEYWORDS = [
    "asurascans", "asura scans", "patreon", "discord", "discord.gg",
    "scanlation", "translator", "proofreader", "editor", "typesetter",
    "cleaner", "raw provider", "scans", "luminousscans", "luminous scans",
    "reaperscans", "reaper scans", "flamecans", "flame scans",
    "alpha scans", "alphascans", "cosmic scans", "cosmicscans",
    "voidscans", "void scans", "read more", "subscribe", "follow us",
    "support us", "buy me a coffee", "ko-fi", "paypal", "website",
    "chapter release", "join our", "recruiting", "we need", "apply now"
]

PAGE_NUMBER_PATTERN = re.compile(r'^\d{1,3}$')

WATERMARK_PATTERNS = [
    "watermark", "wm", "logo", "credit", "source"
]


def is_cover_or_poster(image_path: str, vlm_data: dict, ocr_text: str) -> bool:
    vl_desc = vlm_data.get("visual_description", "").lower()
    ocr_lower = ocr_text.lower()
    for kw in COVER_POSTER_KEYWORDS:
        if kw in vl_desc or kw in ocr_lower:
            return True
    if vlm_data.get("panel_type") == "establishing" and not ocr_text.strip():
        img_bgr = cv2.imread(image_path)
        if img_bgr is not None:
            h, w = img_bgr.shape[:2]
            if h > 1500 and w > 800:
                gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
                colorfulness = np.std(gray)
                if colorfulness > 55:
                    return True
    rgb_mean = cv2.imread(image_path)
    if rgb_mean is not None:
        mean_color = rgb_mean.mean(axis=(0,1))
        if mean_color.max() > 200 and mean_color.min() > 180:
            return True
    return False


def filter_promo_text(text: str) -> tuple:
    if not text.strip():
        return "", 0
    words = text.split()
    filtered = []
    promo_count = 0
    for word in words:
        lower_word = word.lower().strip(".,;:!?()")
        is_promo = False
        for kw in PROMO_FILTER_KEYWORDS:
            if kw in lower_word or lower_word in kw:
                is_promo = True
                break
        if PAGE_NUMBER_PATTERN.match(word.strip()):
            is_promo = True
        for wm in WATERMARK_PATTERNS:
            if wm in lower_word:
                is_promo = True
                break
        if is_promo:
            promo_count += 1
        else:
            filtered.append(word)
    cleaned = " ".join(filtered).strip()
    if promo_count >= 2 or (len(words) > 0 and promo_count / len(words) > 0.5):
        return "", promo_count
    return cleaned, promo_count


def process_single_panel(pidx, panel_info, config, reader, rate_limiter):
    panel_path = panel_info["path"]
    
    page_text = ""
    try:
        results, _ = reader(panel_path)
        if results:
            lines = [entry[1] for entry in results]
            page_text = " ".join(lines)
    except Exception as e:
        print(f"\n[AGENT 1] OCR error on panel {pidx + 1}: {e}")

    cleaned_text, promo_score = filter_promo_text(page_text)

    vlm_data = describe_image_with_vlm(panel_path, config, rate_limiter)
    
    is_cover = is_cover_or_poster(panel_path, vlm_data, page_text)

    vlm_desc_lower = vlm_data.get("visual_description", "").lower()
    is_meta = False
    if promo_score >= 2 or any(kw in vlm_desc_lower for kw in ["promo", "credits", "watermark", "scanlation", "credit page"]):
        is_meta = True
    
    if is_cover:
        is_meta = True

    panel_type = vlm_data.get("panel_type", panel_info.get("type", "standard"))
    if is_cover:
        panel_type = "cover_poster"
    
    return {
        "panel_id": pidx + 1,
        "panel_type": panel_type,
        "bounding_box": panel_info["bbox"],
        "dialogue": cleaned_text,
        "narration": "",
        "sfx": "",
        "visual_description": vlm_data.get("visual_description", ""),
        "emotion_intensity": vlm_data.get("emotion_intensity", 5),
        "emotion_type": vlm_data.get("emotion_type", "neutral"),
        "characters_visible": vlm_data.get("characters_visible", []),
        "is_key_moment": vlm_data.get("is_key_moment", False),
        "is_meta": is_meta,
        "is_cover_poster": is_cover,
        "promo_score": promo_score
    }

def run(scraped_dir: str = None, output_dir: str = None, ocr_output: str = None, project: str = "default"):
    if scraped_dir and scraped_dir.endswith('.pdf'):
        print(f"[AGENT 1] PDF path provided: {scraped_dir}, looking for scraped images...")
        pdf_name = os.path.splitext(os.path.basename(scraped_dir))[0]
        workspace = get_workspace_dir()
        scraped_dir = os.path.join(workspace, "projects", pdf_name, "chapter_1", "scraped")
        output_dir = os.path.join(workspace, "projects", pdf_name, "chapter_1", "panels")
        ocr_output = os.path.join(workspace, "projects", pdf_name, "chapter_1", "ocr_raw.json")
        print(f"[AGENT 1] Using scraped_dir: {scraped_dir}")
    
    print("[AGENT 1] Starting v2 Extraction + RapidOCR + YOLO + VLM...")
    config = load_config()
    os.makedirs(output_dir, exist_ok=True)
    
    print("[AGENT 1] Initializing RapidOCR...")
    reader = RapidOCR()
    
    image_files = sorted(
        glob.glob(os.path.join(scraped_dir, "*.png")) +
        glob.glob(os.path.join(scraped_dir, "*.jpg"))
    )
    
    if not image_files:
        print(f"[AGENT 1] No images found in {scraped_dir}")
        return [], ocr_output
    
    panel_list = []
    start_idx = 1
    for img_path in tqdm(image_files, desc="Detecting Panels"):
        panels = get_panels(img_path, output_dir, start_idx)
        panel_list.extend(panels)
        start_idx += len(panels)
        
    print(f"[AGENT 1] Detected {len(panel_list)} panels.")
    
    rate_limiter = RateLimiter(requests_per_minute=35)
    max_workers = config.get("max_vlm_workers", 4)
    
    ocr_results = []
    
    # Send a dummy NIM call to warm up the endpoint and prevent 404 cold-start errors
    api_key = get_api_key(config)
    if api_key:
        print("[AGENT 1] Sending warmup call to NIM VLM...")
        base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
        model_name = config.get("nim_vlm_model", "meta/llama-3.2-11b-vision-instruct")
        client = OpenAI(base_url=base_url, api_key=api_key)
        try:
            # dummy 1x1 black pixel base64
            dummy_b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
            client.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": [{"type": "text", "text": "ping"}, {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{dummy_b64}"}}]}],
                max_tokens=10
            )
            print("[AGENT 1] Warmup complete.")
        except Exception as e:
            print(f"[AGENT 1] Warmup failed: {e}")

    print(f"[AGENT 1] Processing {len(panel_list)} panels (OCR+VLM) in parallel...")
    results_dict = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(process_single_panel, pidx, panel_info, config, reader, rate_limiter): pidx
            for pidx, panel_info in enumerate(panel_list)
        }
        
    for fut in tqdm(as_completed(futures), total=len(panel_list), desc="OCR & VLM"):
        pidx = futures[fut]
        results_dict[pidx] = fut.result()
        
    for pidx in range(len(panel_list)):
        ocr_results.append(results_dict[pidx])
        
    empty_count = sum(1 for p in ocr_results if not p["dialogue"] and not p["visual_description"])
    if len(ocr_results) > 0 and (empty_count / len(ocr_results)) > 0.3:
        print("[AGENT 1] WARNING: >30% of panels have no text or description. Check resolution.")
        
    with open(ocr_output, "w", encoding="utf-8") as f:
        json.dump(ocr_results, f, indent=4)
        
    print(f"[AGENT 1] Done. Extraction saved to {ocr_output}")
    return panel_list, ocr_output


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", help="PDF file path (auto-detects scraped dir)")
    parser.add_argument("--scraped-dir", help="Directory with scraped page images")
    parser.add_argument("--output", help="Output directory for panel images")
    parser.add_argument("--ocr-output", help="Output JSON file for OCR results")
    args = parser.parse_args()
    
    if args.pdf:
        run(scraped_dir=args.pdf)
    elif args.scraped_dir and args.output and args.ocr_output:
        run(scraped_dir=args.scraped_dir, output_dir=args.output, ocr_output=args.ocr_output)
    else:
        parser.error("Either --pdf OR --scraped-dir + --output + --ocr-output required")
