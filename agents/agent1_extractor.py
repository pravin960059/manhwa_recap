""" AGENT 1: OCR / Panel Extractor
Extracts dialogue/panels from either a PDF or scraped images folder.
Supports vertical strip panel auto-cropping and EasyOCR/NVIDIA NIM VLM OCR.
Post-processes panels with merge detection, whitespace trimming, and metadata generation.
Outputs: workspace/panels/*.png + workspace/ocr_raw.txt + workspace/panel_metadata.json
"""
import os
import sys
import json
import base64
import glob
import threading
import time
from pathlib import Path
from tqdm import tqdm
import fitz  # PyMuPDF
from openai import OpenAI
from agents import panel_cropper
from agents.common import load_config, get_workspace_dir, get_api_key


class RateLimiter:
    """Thread-safe rate limiter to space out requests to NIM APIs."""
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


easyocr_lock = threading.Lock()


def extract_text_with_vlm(image_path: str, config: dict, rate_limiter=None) -> str:
    """Uses a hosted NVIDIA NIM Vision Language Model to perform high-fidelity OCR.
    Supports models via OpenAI-compatible endpoint (integrate.api.nvidia.com/v1)
    and PaliGemma endpoint (ai.api.nvidia.com/v1/vlm/google/paligemma).
    """
    api_key = get_api_key(config)
    model_name = config.get("nim_vlm_model", "meta/llama-3.2-11b-vision-instruct")
    if not api_key or api_key == "YOUR_NVIDIA_NIM_API_KEY_HERE":
        raise ValueError("NVIDIA NIM API key is missing for VLM OCR.")
    from io import BytesIO
    from PIL import Image
    import time
    img = Image.open(image_path).convert("RGB")
    buffered = BytesIO()
    img.save(buffered, format="JPEG", quality=85)
    base64_image = base64.b64encode(buffered.getvalue()).decode("utf-8")

    if "paligemma" in model_name.lower():
        if rate_limiter:
            rate_limiter.wait()
        return extract_text_with_paligemma(api_key, base64_image, model_name)

    base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
    client = OpenAI(base_url=base_url, api_key=api_key)
    max_retries = 3
    for attempt in range(max_retries):
        try:
            if rate_limiter:
                rate_limiter.wait()
            response = client.chat.completions.create(
                model=model_name,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    "You are a professional OCR engine. Extract all readable text "
                                    "(dialogue, narration bubbles, sound effects) from this comic/manhwa panel. "
                                    "Maintain natural reading order. Output ONLY the text. No descriptions, no markdown."
                                ),
                            },
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"},
                            },
                        ],
                    }
                ],
                max_tokens=512,
                temperature=0.2,
                timeout=30.0,
            )
            return response.choices[0].message.content.strip()
        except Exception as e:
            if attempt == max_retries - 1:
                raise e
            print(f"\n[AGENT 1] VLM API call failed ({e}). Retrying in 5s (attempt {attempt + 2}/{max_retries})...")
            time.sleep(5)


def extract_text_with_paligemma(api_key: str, base64_image: str, model_name: str) -> str:
    """Uses Google PaliGemma VLM via the dedicated NIM endpoint for OCR.
    Endpoint: POST https://ai.api.nvidia.com/v1/vlm/google/paligemma
    Returns extracted text from the image.
    """
    import urllib.request
    import json
    endpoint = "https://ai.api.nvidia.com/v1/vlm/google/paligemma"
    payload = {
        "messages": [
            {
                "role": "user",
                "content": (
                    "<img src=\"data:image/jpeg;base64," + base64_image + "\" />\n"
                    "ocr"
                ),
            }
        ],
        "temperature": 0.2,
        "max_tokens": 1024,
        "stream": False,
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    choices = result.get("choices", [])
    if not choices:
        raise ValueError(f"PaliGemma returned no choices: {result}")
    return choices[0].get("message", {}).get("content", "").strip()


def describe_image_with_vlm(image_path: str, config: dict, rate_limiter=None) -> str:
    """Uses a hosted NVIDIA NIM Vision Language Model to generate a brief visual description of the panel."""
    api_key = get_api_key(config)
    model_name = config.get("nim_vlm_model", "meta/llama-3.2-11b-vision-instruct")
    if not api_key or api_key == "YOUR_NVIDIA_NIM_API_KEY_HERE":
        print("[AGENT 1] Warning: No VLM API key found. Skipping visual description.")
        return ""
    from io import BytesIO
    from PIL import Image
    import time
    try:
        img = Image.open(image_path).convert("RGB")
        buffered = BytesIO()
        img.save(buffered, format="JPEG", quality=85)
        base64_image = base64.b64encode(buffered.getvalue()).decode("utf-8")
    except Exception as e:
        print(f"[AGENT 1] Error processing image for VLM: {e}")
        return ""

    if "paligemma" in model_name.lower():
        if rate_limiter:
            rate_limiter.wait()
        # Call PaliGemma with caption prompt
        import urllib.request
        import json
        endpoint = "https://ai.api.nvidia.com/v1/vlm/google/paligemma"
        payload = {
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"<img src=\"data:image/jpeg;base64,{base64_image}\" />\n"
                        "caption en"
                    ),
                }
            ],
            "temperature": 0.2,
            "max_tokens": 128,
            "stream": False,
        }
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            choices = result.get("choices", [])
            if choices:
                return choices[0].get("message", {}).get("content", "").strip()
        except Exception as e:
            print(f"[AGENT 1] PaliGemma caption error: {e}")
            return ""

    # OpenAI compatible models (e.g. Llama vision)
    base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
    client = OpenAI(base_url=base_url, api_key=api_key)
    max_retries = 3
    for attempt in range(max_retries):
        try:
            if rate_limiter:
                rate_limiter.wait()
            response = client.chat.completions.create(
                model=model_name,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    "Describe what is happening in this comic/manhwa panel in one brief, clear sentence. "
                                    "Focus on characters, actions, expressions, and key visual elements. "
                                    "Do NOT transcribe text. Output ONLY the description."
                                ),
                            },
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"},
                            },
                        ],
                    }
                ],
                max_tokens=128,
                temperature=0.4,
                timeout=30.0,
            )
            return response.choices[0].message.content.strip()
        except Exception as e:
            if attempt == max_retries - 1:
                print(f"[AGENT 1] VLM description error: {e}")
                return ""
            time.sleep(2)
    return ""


def process_single_panel(pidx, panel_path, config, reader, rate_limiter):
    ocr_engine = config.get("ocr_engine", "easyocr")
    page_text = ""
    if ocr_engine == "nvidia-vision":
        try:
            page_text = extract_text_with_vlm(panel_path, config, rate_limiter)
        except Exception as e:
            print(f"\n[AGENT 1] VLM OCR error on panel {pidx + 1}: {e}")
    elif reader:
        try:
            with easyocr_lock:
                results = reader.readtext(panel_path, detail=0)
            page_text = " ".join(results).strip()
        except Exception as e:
            print(f"\n[AGENT 1] OCR error on panel {pidx + 1}: {e}")

    cleaned_text = cleanup_ocr_text(page_text)
    desc_text = describe_image_with_vlm(panel_path, config, rate_limiter)
    return cleaned_text, desc_text


def cleanup_ocr_text(text: str) -> str:
    if not text:
        return ""
    
    # Common scanlation team promotional words/lines to filter out
    promo_keywords = [
        "asurascans", "asura", "patreon", "discord.gg", "discord", 
        "proofreader", "translator", "cleaner", "redrawer", "typesetter", 
        "quality", "flamescans", "flame scans", "reaperscans", "reaper scans", 
        "scanlation", "scanlations", "watermark", "reapercomics", "asuracomic",
        "flamecomics", "flame comic", "asura scans", "asura comic"
    ]
    
    lines = text.split("\n")
    cleaned_lines = []
    for line in lines:
        line_clean = line.strip()
        if not line_clean:
            continue
        line_lower = line_clean.lower()
        
        # If the line contains a promo keyword, check if we should discard it
        is_promo = False
        for kw in promo_keywords:
            if kw in line_lower:
                # If the line is short or contains multiple keywords, it is promotional noise
                if len(line_clean) < 60 or any(other in line_lower for other in promo_keywords if other != kw):
                    is_promo = True
                    break
        if is_promo:
            continue
            
        # Fix speaker tagging errors on this line
        import re
        pattern = r'^(phew|ah|oh|ugh|sigh|wait|stop|no|yes|grr|pant|gasp|cough)\s*:\s*(.*)$'
        match = re.match(pattern, line_clean, re.IGNORECASE)
        if match:
            line_clean = match.group(2)
            
        cleaned_lines.append(line_clean.strip())
        
    return " ".join(cleaned_lines).strip()


def run(
    pdf_path: str = None,
    scraped_dir: str = None,
    output_dir: str = None,
    ocr_output: str = None,
    project: str = "default",
    chapters: str = "all",
    from_chapter: int = 1,
    pages: int = 50,
):
    """Extract panels from PDF or scraped image dir, crop, OCR, and post-process."""
    print("[AGENT 1] Starting extraction + OCR...")
    config = load_config()
    workspace_dir = get_workspace_dir()
    if not output_dir:
        output_dir = os.path.join(workspace_dir, "panels")
    if not ocr_output:
        ocr_output = os.path.join(workspace_dir, "ocr_raw.txt")

    metadata_path = os.path.join(os.path.dirname(ocr_output), "panel_metadata.json")

    # Check if already done
    if os.path.exists(ocr_output) and os.path.getsize(ocr_output) > 10:
        is_fresh = True
        if pdf_path and os.path.exists(pdf_path):
            if os.path.getmtime(ocr_output) < os.path.getmtime(pdf_path):
                is_fresh = False
        elif scraped_dir and os.path.exists(scraped_dir):
            src_files = (glob.glob(os.path.join(scraped_dir, "*.png")) +
                         glob.glob(os.path.join(scraped_dir, "*.jpg")) +
                         glob.glob(os.path.join(scraped_dir, "*.jpeg")))
            if src_files:
                newest_src = max(os.path.getmtime(f) for f in src_files)
                if os.path.getmtime(ocr_output) < newest_src:
                    is_fresh = False
            else:
                is_fresh = False
        else:
            is_fresh = False

        if is_fresh and os.path.exists(metadata_path) and os.path.getsize(metadata_path) > 10:
            print(f"[AGENT 1] Panels and OCR already generated (up-to-date). Skipping.")
            panels_found = []
            if os.path.exists(output_dir):
                panels_found = sorted(glob.glob(os.path.join(output_dir, "panel_*.png")))
            return panels_found, ocr_output

    os.makedirs(output_dir, exist_ok=True)

    ocr_engine = config.get("ocr_engine", "easyocr")
    print(f"[AGENT 1] OCR Engine: {ocr_engine}")
    reader = None
    if ocr_engine == "easyocr":
        import easyocr
        try:
            print("[AGENT 1] Initializing EasyOCR with GPU...")
            reader = easyocr.Reader(["en"], gpu=True, verbose=False)
        except Exception as e:
            print(f"[AGENT 1] GPU init failed ({e}). Falling back to CPU...")
            reader = easyocr.Reader(["en"], gpu=False, verbose=False)

    all_text = []
    panel_paths = []
    page_ocr_list = []
    page_desc_list = []
    panel_meta = []

    rate_limiter = RateLimiter(requests_per_minute=35)
    max_workers = config.get("max_vlm_workers", 4)

    if pdf_path:
        doc = fitz.open(pdf_path)
        dpi = config.get("pdf_dpi", 150)
        mat = fitz.Matrix(dpi / 72, dpi / 72)
        page_count = min(pages, len(doc))
        for page_num in tqdm(range(page_count), desc="Extracting panels"):
            page = doc[page_num]
            pix = page.get_pixmap(matrix=mat)
            panel_name = f"panel_{str(page_num + 1).zfill(3)}.png"
            panel_path = os.path.join(output_dir, panel_name)
            pix.save(panel_path)
            panel_paths.append(panel_path)
            
            panel_meta.append({
                "id": page_num + 1,
                "panel_number": page_num + 1,
                "file": panel_name,
                "width": pix.width,
                "height": pix.height,
                "included": True
            })

        print(f"[AGENT 1] Processing {page_count} pages in parallel with {max_workers} workers...")
        from concurrent.futures import ThreadPoolExecutor, as_completed
        results_dict = {}
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(process_single_panel, pidx, panel_path, config, reader, rate_limiter): pidx
                for pidx, panel_path in enumerate(panel_paths)
            }
            for fut in tqdm(as_completed(futures), total=len(panel_paths), desc="OCR & VLM"):
                pidx = futures[fut]
                results_dict[pidx] = fut.result()

        for pidx in range(len(panel_paths)):
            cleaned_text, desc_text = results_dict.get(pidx, ("", ""))
            page_ocr_list.append(cleaned_text)
            page_desc_list.append(desc_text)
            panel_text = f"Dialogue: {cleaned_text} | Visual Description: {desc_text}"
            all_text.append(f"[PANEL {pidx + 1}] {panel_text}")

        doc.close()
    elif scraped_dir:
        image_files = sorted(
            glob.glob(os.path.join(scraped_dir, "*.png"))
            + glob.glob(os.path.join(scraped_dir, "*.jpg"))
            + glob.glob(os.path.join(scraped_dir, "*.jpeg"))
        )
        for idx, img_path in enumerate(tqdm(image_files, desc="Cropping panels")):
            panels = panel_cropper.crop_panels(img_path, output_dir, start_index=len(panel_paths) + 1)
            panel_paths.extend(panels)
        print(f"[AGENT 1] Cropped {len(panel_paths)} panels from {len(image_files)} source images.")

        # Post-process: merge detection, whitespace trim
        panel_paths, panel_meta = panel_cropper.post_process_panels(output_dir)
        print(f"[AGENT 1] Post-processed: {len(panel_paths)} panels after merge/trim.")

        # OCR & VLM in parallel
        if reader or ocr_engine == "nvidia-vision":
            print(f"[AGENT 1] Processing {len(panel_paths)} panels in parallel with {max_workers} workers...")
            from concurrent.futures import ThreadPoolExecutor, as_completed
            results_dict = {}
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(process_single_panel, pidx, panel_path, config, reader, rate_limiter): pidx
                    for pidx, panel_path in enumerate(panel_paths)
                }
                for fut in tqdm(as_completed(futures), total=len(panel_paths), desc="OCR & VLM"):
                    pidx = futures[fut]
                    results_dict[pidx] = fut.result()

            for pidx in range(len(panel_paths)):
                cleaned_text, desc_text = results_dict.get(pidx, ("", ""))
                page_ocr_list.append(cleaned_text)
                page_desc_list.append(desc_text)
                panel_text = f"Dialogue: {cleaned_text} | Visual Description: {desc_text}"
                all_text.append(f"[PANEL {pidx + 1}] {panel_text}")

    else:
        print("[AGENT 1] ERROR: Must provide either --pdf or --scraped-dir")
        return [], ""

    # Save panel_metadata.json
    for i, meta in enumerate(panel_meta):
        if i < len(page_ocr_list):
            meta["ocr_text"] = page_ocr_list[i]
            meta["visual_description"] = page_desc_list[i]
    with open(metadata_path, "w", encoding="utf-8") as f:
        json.dump(panel_meta, f, indent=2)
    print(f"[AGENT 1] Panel metadata saved: {metadata_path} ({len(panel_meta)} panels)")

    with open(ocr_output, "w", encoding="utf-8") as f:
        f.write("\n".join(all_text))
    print(f"[AGENT 1] Done -> {len(panel_paths)} panels => {output_dir}")
    print(f"[AGENT 1] OCR => {ocr_output}")
    return panel_paths, ocr_output


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Extract + OCR panels from PDF or scraped images")
    parser.add_argument("--pdf", default=None, help="Path to source PDF")
    parser.add_argument("--scraped-dir", default=None, help="Directory of scraped page images")
    parser.add_argument("--output", default=None, help="Output panels directory")
    parser.add_argument("--ocr-output", default=None, help="OCR text output path")
    parser.add_argument("--pages", type=int, default=50, help="Max pages from PDF")
    args = parser.parse_args()
    run(pdf_path=args.pdf, scraped_dir=args.scraped_dir, output_dir=args.output,
        ocr_output=args.ocr_output, pages=args.pages)
