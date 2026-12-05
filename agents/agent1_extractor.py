import os
import sys
import re
import json
import base64
import glob
import threading
import time
import cv2
import numpy as np
from pathlib import Path
from tqdm import tqdm
from concurrent.futures import ThreadPoolExecutor, as_completed
from openai import OpenAI
from ultralytics import YOLO
from rapidocr_onnxruntime import RapidOCR
from tenacity import retry, wait_exponential, stop_after_attempt
from agents.common import load_config, get_workspace_dir, get_api_key, check_nim_health, get_logger, call_nim_vlm
from agents.panel_cropper import crop_panels, post_process_panels

log = get_logger("agent1")

HANGUL_RE = re.compile(r'[가-힯ᄀ-ᇿ㄰-㆏]')
SFX_PATTERN = re.compile(r'^[A-Z\s]{1,15}$')


def detect_korean_text(text):
    return bool(HANGUL_RE.search(text))


def classify_text_segments(ocr_text):
    if not ocr_text.strip():
        return "", "", ""
    dialogue_parts = []
    sfx_parts = []
    for segment in ocr_text.split():
        if detect_korean_text(segment):
            sfx_parts.append(segment)
        elif SFX_PATTERN.match(segment) and len(segment) <= 10:
            sfx_parts.append(segment)
        else:
            dialogue_parts.append(segment)
    return " ".join(dialogue_parts), " ".join(sfx_parts), ""

_yolo_model = None

def get_yolo_model():
    global _yolo_model
    if _yolo_model is None:
        try:
            _yolo_model = YOLO("leoxs22/manga-panel-detector-yolo26n")
        except Exception as e:
            log.warning(f"YOLO model load failed: {e}")
    return _yolo_model

class RateLimiter:
    def __init__(self, requests_per_minute):
        self.delay = 60.0 / requests_per_minute if requests_per_minute > 0 else 0
        self.lock = threading.Lock()
        self.last_call = 0.0

    def wait(self):
        if self.delay <= 0:
            return
        with self.lock:
            now = time.time()
            elapsed = now - self.last_call
            if elapsed < self.delay:
                time.sleep(self.delay - elapsed)
            self.last_call = time.time()

def extract_panels_cv2(image_path, output_dir, start_index):
    img = cv2.imread(image_path)
    if img is None:
        return []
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
    bounding_boxes.sort(key=lambda b: (b[1] // 100, b[0]))

    panel_paths = []
    for idx, (x, y, w, h) in enumerate(bounding_boxes):
        panel = img[y:y+h, x:x+w]
        filename = os.path.join(output_dir, f"panel_{start_index + idx:04d}.png")
        cv2.imwrite(filename, panel)
        panel_paths.append({"path": filename, "bbox": [x, y, x+w, y+h], "type": "standard"})
    return panel_paths

def extract_panels_yolo(image_path, output_dir, start_index):
    model = get_yolo_model()
    if model is None:
        return []
    results = model(image_path, verbose=False)
    img = cv2.imread(image_path)
    if img is None:
        return []
    boxes = results[0].boxes.xyxy.cpu().numpy()
    boxes = sorted(boxes, key=lambda b: b[1])
    panel_paths = []
    for idx, box in enumerate(boxes):
        x1, y1, x2, y2 = map(int, box)
        panel = img[y1:y2, x1:x2]
        filename = os.path.join(output_dir, f"panel_{start_index + idx:04d}.png")
        cv2.imwrite(filename, panel)
        panel_paths.append({"path": filename, "bbox": [x1, y1, x2, y2], "type": "yolo_extracted"})
    return panel_paths

def get_panels(image_path, output_dir, start_index):
    # Phase 3: Subject-Safe Seam & Panel Detection (100% Crop Safety Gate)
    try:
        from agents.perception_engine import ClassicalPanelDetector, SubjectDetector
        from agents.crop_validator import validate_and_refine_crops
        img = cv2.imread(image_path)
        if img is not None:
            h, w = img.shape[:2]
            detector = ClassicalPanelDetector()
            raw_crops = detector.detect_panels(img)
            subj_detector = SubjectDetector()
            subjects = subj_detector.detect_subjects(img)
            safe_crops = validate_and_refine_crops(raw_crops, subjects, image_width=w, image_height=h)
            if safe_crops:
                result = []
                for idx, sc in enumerate(safe_crops):
                    panel = img[sc.y:sc.y2, sc.x:sc.x2]
                    filename = os.path.join(output_dir, f"panel_{start_index + idx:04d}.png")
                    cv2.imwrite(filename, panel)
                    result.append({
                        "path": filename,
                        "bbox": [sc.x, sc.y, sc.x2, sc.y2],
                        "type": "subject_safe_crop"
                    })
                return result
    except Exception as e:
        log.warning(f"Subject-safe detection failed, falling back: {e}")

    try:
        cropped = crop_panels(image_path, output_dir, start_index=start_index, enable_merge=True)
        if cropped:
            result = []
            for i, cp in enumerate(sorted(cropped)):
                from PIL import Image
                im = Image.open(cp)
                result.append({
                    "path": cp,
                    "bbox": [0, 0, im.width, im.height],
                    "type": "cropped"
                })
                im.close()
            return result
    except Exception as e:
        log.warning(f"panel_cropper failed, falling back: {e}")

    panels = extract_panels_cv2(image_path, output_dir, start_index)
    if len(panels) <= 1:
        try:
            yolo_panels = extract_panels_yolo(image_path, output_dir, start_index)
            if yolo_panels:
                panels = yolo_panels
        except Exception as e:
            log.warning(f"YOLO fallback failed: {e}")
            img = cv2.imread(image_path)
            if img is not None:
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
        if (y2 - y1) > 2000:
            img = cv2.imread(p["path"])
            if img is not None:
                h, w = img.shape[:2]
                chunk_h = 2000
                for i in range(0, h, chunk_h):
                    chunk = img[i:i+chunk_h, 0:w]
                    filename = os.path.join(output_dir, f"panel_{start_index + len(final_panels):04d}_slice.png")
                    cv2.imwrite(filename, chunk)
                    final_panels.append({"path": filename, "bbox": [x1, y1 + i, x2, min(y1 + i + chunk_h, y2)], "type": "sliced_panel"})
                try:
                    os.remove(p["path"])
                except Exception:
                    pass
        else:
            final_panels.append(p)
    return final_panels

class VLMCircuitBreaker:
    """Stops calling VLM after too many consecutive failures."""
    def __init__(self, threshold=5):
        self.threshold = threshold
        self.consecutive_failures = 0
        self.tripped = False
        self.lock = threading.Lock()

    def record_success(self):
        with self.lock:
            self.consecutive_failures = 0

    def record_failure(self):
        with self.lock:
            self.consecutive_failures += 1
            if self.consecutive_failures >= self.threshold:
                self.tripped = True
                log.error(f"Circuit breaker TRIPPED after {self.consecutive_failures} consecutive VLM failures — skipping remaining VLM calls")

    def is_open(self):
        return self.tripped

_circuit_breaker = VLMCircuitBreaker(threshold=5)

@retry(wait=wait_exponential(min=1, max=10), stop=stop_after_attempt(2))
def call_vlm_with_retry(client, model_name, prompt, base64_image):
    """Traced VLM call with retry logic."""
    return call_nim_vlm(client, model_name, prompt, base64_image, max_tokens=512, temperature=0.2, timeout=30.0)

def describe_image_with_vlm(image_path, config, rate_limiter, known_characters=None):
    if not check_nim_health(config):
        return _vlm_fallback()
    if _circuit_breaker.is_open():
        return _vlm_fallback()

    api_key = get_api_key(config)
    model_name = config.get("nim_vlm_model", "meta/llama-3.2-11b-vision-instruct")
    fallback_model = config.get("nim_vlm_fallback", "nvidia/llama-3.1-nemotron-nano-vl-8b-v1")
    if not api_key:
        return _vlm_fallback()

    from io import BytesIO
    from PIL import Image
    try:
        img = Image.open(image_path).convert("RGB")
        # Downscale to max 512px — reduces payload ~80%, prevents timeouts
        max_dim = 512
        if max(img.size) > max_dim:
            ratio = max_dim / max(img.size)
            img = img.resize((int(img.width * ratio), int(img.height * ratio)), Image.LANCZOS)
        buffered = BytesIO()
        img.save(buffered, format="JPEG", quality=80)
        base64_image = base64.b64encode(buffered.getvalue()).decode("utf-8")
    except Exception as e:
        log.debug(f"Image encoding failed for {image_path}: {e}")
        return _vlm_fallback()

    base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
    client = OpenAI(base_url=base_url, api_key=api_key)

    char_grounding = ""
    if known_characters:
        char_list = ", ".join(known_characters[:30])
        char_grounding = (
            f"\nKnown characters in this series: [{char_list}]. "
            "You MUST use their EXACT name from this list if you recognize the character visually. "
            "Do NOT use generic labels like 'man', 'woman', 'figure', 'warrior', 'swordsman', 'person', or 'character'. "
            "If you see a known character, use their NAME. "
            "For genuinely NEW characters not in the list, describe them with a DISTINCTIVE physical descriptor (e.g. 'scarred barbarian with axe', 'white-haired elf mage') "
            "instead of generic labels. Only use a proper name if it's clearly visible in dialogue text.\n"
        )

    prompt = (
        "Analyze this manhwa panel and return ONLY a valid JSON object. Do NOT wrap in markdown.\n"
        + char_grounding +
        "{\n"
        '  "visual_description": "<Brief 1 sentence description of actions/characters>",\n'
        '  "emotion_intensity": <1-10>,\n'
        '  "emotion_type": "<tension|battle|tender|suspense|triumph|neutral>",\n'
        '  "panel_type": "<action|dialogue|establishing|reaction>",\n'
        '  "characters_visible": ["<Name>"],\n'
        '  "is_key_moment": <true|false>,\n'
        '  "is_metadata_or_credits": <true|false>\n'
        "}"
    )

    for attempt_model in [model_name, fallback_model]:
        try:
            rate_limiter.wait()
            response = call_vlm_with_retry(client, attempt_model, prompt, base64_image)
            text = response.choices[0].message.content.strip()
            text = text.replace("```json", "").replace("```", "").strip()
            result = json.loads(text)
            _circuit_breaker.record_success()
            return result
        except json.JSONDecodeError:
            log.warning(f"VLM returned invalid JSON for {image_path} (model={attempt_model})")
            _circuit_breaker.record_success()
            break
        except Exception as e:
            log.warning(f"VLM failed for {image_path} (model={attempt_model}): {e}")
            if attempt_model == fallback_model:
                _circuit_breaker.record_failure()

    return _vlm_fallback()

def _vlm_fallback(ocr_text=""):
    has_text = bool(ocr_text and ocr_text.strip())
    return {
        "visual_description": "",
        "emotion_intensity": 5,
        "emotion_type": "neutral",
        "panel_type": "dialogue" if has_text else "action",
        "characters_visible": [],
        "is_key_moment": False,
        "is_metadata_or_credits": False
    }

METADATA_PATTERNS = [
    r"next\s*chapter", r"chapter\s*\d+\s*prev", r"chapter\s*end", r"end\s*of\s*chapter",
    r"support\s*us", r"join\s*(our\s*)?(discord|patreon)", r"patreon", r"discord", r"paypal", r"kofi",
    r"copyright", r"all\s*rights\s*reserved", r"scanlation\s*by", r"scanlation",
    r"don.t\s*forget\s*to", r"like\s*(and|&)\s*subscribe",
    r"check\s*out\s*our", r"read\s*(more|next)",
    r"prev\s*chapter", r"toc", r"table\s*of\s*contents",
    r"read\s*at", r"visit\s*us", r"follow\s*us",
    r"this\s*chapter\s*brought", r"sponsored",
    r"click\s*here", r"tap\s*here",
    r"released\s*by", r"translated\s*by", r"translation",
    r"asura\s*scans", r"reaper\s*scans", r"flame\s*comics", r"luminous\s*scans", r"void\s*scans", r"zero\s*scans",
    r"proofreader", r"typesetter", r"cleaner", r"raws", r"pr:", r"tl:", r"qc:", r"ed:",
    r"author\s*:", r"artist\s*:", r"original\s*story", r"publisher",
    r"^chapter\s*\d+$", r"^ch\.\s*\d+$", r"to\s*be\s*continued"
]


def _is_metadata_panel(cleaned_text, vlm_data, pidx=0, total_panels=100):
    if vlm_data.get("is_metadata_or_credits", False):
        return True
    if pidx == 0 or pidx >= total_panels - 2:
        txt_low = cleaned_text.lower()
        if any(kw in txt_low for kw in ["chapter", "credit", "scan", "season", "author", "artist", "end", "discord", "patreon", "support"]):
            return True
    if cleaned_text.strip():
        for pat in METADATA_PATTERNS:
            if re.search(pat, cleaned_text, re.IGNORECASE):
                return True
    no_chars = not vlm_data.get("characters_visible")
    short = len(cleaned_text) < 40
    no_desc = not vlm_data.get("visual_description", "").strip()
    if no_chars and short and no_desc:
        return True
    return False


def process_single_panel(pidx, panel_info, config, reader, rate_limiter, known_characters=None, total_panels=100):
    panel_path = panel_info["path"]
    bbox = panel_info["bbox"]
    panel_w = bbox[2] - bbox[0]
    panel_h = bbox[3] - bbox[1]

    # Skip tiny fragments or extreme aspect ratio slices (metadata banners, watermarks)
    if panel_w < 150 or panel_h < 80 or (panel_w * panel_h < 25000):
        return {
            "panel_id": pidx + 1, "panel_type": "metadata",
            "bounding_box": bbox, "dialogue": "", "narration": "", "sfx": "",
            "visual_description": "", "emotion_intensity": 1, "emotion_type": "neutral",
            "characters_visible": [], "is_key_moment": False, "is_metadata": True,
        }

    page_text = ""
    try:
        results, _ = reader(panel_path)
        if results:
            lines = [entry[1] for entry in results]
            page_text = " ".join(lines)
    except Exception as e:
        log.debug(f"OCR error on panel {pidx + 1}: {e}")

    promo_keywords = ["asurascans", "patreon", "discord", "scanlation"]
    cleaned_lines = []
    for line in page_text.split():
        if len(line) < 60 and any(kw in line.lower() for kw in promo_keywords):
            continue
        cleaned_lines.append(line)
    cleaned_text = " ".join(cleaned_lines).strip()

    # Early metadata detection before VLM (saves API calls)
    for pat in METADATA_PATTERNS:
        if re.search(pat, cleaned_text, re.IGNORECASE):
            return {
                "panel_id": pidx + 1, "panel_type": "metadata",
                "bounding_box": bbox, "dialogue": cleaned_text, "narration": "", "sfx": "",
                "visual_description": "", "emotion_intensity": 1, "emotion_type": "neutral",
                "characters_visible": [], "is_key_moment": False, "is_metadata": True,
            }

    dialogue, sfx, narration = classify_text_segments(cleaned_text)

    vlm_data = describe_image_with_vlm(panel_path, config, rate_limiter, known_characters)
    is_metadata = _is_metadata_panel(cleaned_text, vlm_data, pidx=pidx, total_panels=total_panels)

    return {
        "panel_id": pidx + 1,
        "panel_type": vlm_data.get("panel_type", panel_info.get("type", "standard")),
        "bounding_box": bbox,
        "dialogue": dialogue,
        "narration": narration,
        "sfx": sfx,
        "visual_description": vlm_data.get("visual_description", ""),
        "emotion_intensity": vlm_data.get("emotion_intensity", 5),
        "emotion_type": vlm_data.get("emotion_type", "neutral"),
        "characters_visible": vlm_data.get("characters_visible", []),
        "is_key_moment": vlm_data.get("is_key_moment", False),
        "is_metadata": is_metadata,
    }

def run(scraped_dir=None, output_dir=None, ocr_output=None, project="default", known_characters=None):
    if scraped_dir and scraped_dir.endswith('.pdf'):
        pdf_name = os.path.splitext(os.path.basename(scraped_dir))[0]
        workspace = get_workspace_dir()
        scraped_dir = os.path.join(workspace, "projects", pdf_name, "chapter_1", "scraped")
        output_dir = os.path.join(workspace, "projects", pdf_name, "chapter_1", "panels")
        ocr_output = os.path.join(workspace, "projects", pdf_name, "chapter_1", "ocr_raw.json")

    log.info("Starting Extraction (RapidOCR + YOLO + VLM)...")
    config = load_config()

    if known_characters is None:
        try:
            from agents.memory import get_character_catalog
            catalog = get_character_catalog(project)
            known_characters = sorted(catalog.keys(), key=lambda k: -catalog[k].get("appearances", 0))[:20]
            if known_characters:
                log.info(f"Loaded {len(known_characters)} known characters from memory")
        except Exception:
            known_characters = []
    os.makedirs(output_dir, exist_ok=True)
    
    if os.path.exists(ocr_output):
        log.info(f"Using cached extraction results from {ocr_output}")
        with open(ocr_output, "r", encoding="utf-8") as f:
            ocr_results = json.load(f)
        return [], ocr_output

    log.info("Initializing RapidOCR...")
    from agents.hw_accel import patch_rapidocr_openvino
    patch_rapidocr_openvino()  # route OCR onto Intel iGPU/NPU when available (CPU fallback)
    reader = RapidOCR()

    image_files = sorted(
        glob.glob(os.path.join(scraped_dir, "*.png")) +
        glob.glob(os.path.join(scraped_dir, "*.jpg")) +
        glob.glob(os.path.join(scraped_dir, "*.webp"))
    )
    if not image_files:
        log.error(f"No images found in {scraped_dir}")
        return [], ocr_output

    panel_list = []
    start_idx = 1
    for img_path in tqdm(image_files, desc="Detecting Panels"):
        panels = get_panels(img_path, output_dir, start_idx)
        panel_list.extend(panels)
        start_idx += len(panels)

    log.info(f"Detected {len(panel_list)} panels.")

    if panel_list:
        try:
            refined_paths, _ = post_process_panels(output_dir)
            log.info(f"Post-processed panels: {len(refined_paths)} after merge+trim")
        except Exception as e:
            log.warning(f"Panel post-processing failed (non-fatal): {e}")

    global _circuit_breaker
    _circuit_breaker = VLMCircuitBreaker(threshold=5)
    rate_limiter = RateLimiter(config.get("vlm_requests_per_minute", 20))
    max_workers = config.get("max_vlm_workers", 2)

    if check_nim_health(config):
        log.info("Sending warmup call to NIM VLM...")
        api_key = get_api_key(config)
        if api_key:
            base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
            model_name = config.get("nim_vlm_model", "meta/llama-3.2-11b-vision-instruct")
            client = OpenAI(base_url=base_url, api_key=api_key)
            try:
                dummy_b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
                call_nim_vlm(client, model_name, "ping", dummy_b64, max_tokens=10, temperature=0.1, timeout=10.0)
                log.info("Warmup complete.")
            except Exception as e:
                log.warning(f"Warmup failed: {e}")
    else:
        log.info("NIM not available — running in degraded mode (OCR only, no VLM)")

    log.info(f"Processing {len(panel_list)} panels (OCR+VLM) in parallel...")
    results_dict = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(process_single_panel, pidx, panel_info, config, reader, rate_limiter, known_characters, len(panel_list)): pidx
            for pidx, panel_info in enumerate(panel_list)
        }
        for fut in tqdm(as_completed(futures), total=len(panel_list), desc="OCR & VLM"):
            pidx = futures[fut]
            results_dict[pidx] = fut.result()

    ocr_results = [results_dict[pidx] for pidx in range(len(panel_list))]

    metadata_count = sum(1 for p in ocr_results if p.get("is_metadata"))
    if metadata_count > 0:
        log.info(f"Filtering {metadata_count} metadata/credit panels")
        ocr_results = [p for p in ocr_results if not p.get("is_metadata")]

    empty_count = sum(1 for p in ocr_results if not p["dialogue"] and not p["visual_description"])
    if len(ocr_results) > 0 and (empty_count / len(ocr_results)) > 0.3:
        log.warning(">30% of panels have no text or description. Consider higher resolution.")

    with open(ocr_output, "w", encoding="utf-8") as f:
        json.dump(ocr_results, f, indent=4)

    log.info(f"Extraction saved to {ocr_output}")
    return panel_list, ocr_output

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", help="PDF file path")
    parser.add_argument("--scraped-dir", help="Directory with scraped page images")
    parser.add_argument("--output", help="Output directory for panel images")
    parser.add_argument("--ocr-output", help="Output JSON file for OCR results")
    parser.add_argument("--project", default="default", help="Project/series name for character memory")
    args = parser.parse_args()
    if args.pdf:
        run(scraped_dir=args.pdf, project=args.project)
    elif args.scraped_dir and args.output and args.ocr_output:
        run(scraped_dir=args.scraped_dir, output_dir=args.output, ocr_output=args.ocr_output, project=args.project)
    else:
        parser.error("Either --pdf OR --scraped-dir + --output + --ocr-output required")
