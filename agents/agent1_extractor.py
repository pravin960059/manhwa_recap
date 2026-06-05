"""
AGENT 1: PDF Panel Extractor + OCR (OCR 3.0 support)
- Renders each PDF page as high-res PNG
- Runs OCR on each panel (supports local EasyOCR or Nvidia NIM Vision LLM)
- Outputs: workspace/panels/*.png + workspace/ocr_raw.txt
"""

import fitz  # PyMuPDF
import os
import json
import base64
from pathlib import Path
from tqdm import tqdm
from openai import OpenAI

def load_config():
    config_path = "config/settings.json"
    if os.path.exists(config_path):
        with open(config_path) as f:
            return json.load(f)
    return {}

def extract_text_with_vlm(image_path: str, config: dict) -> str:
    """Uses a hosted NVIDIA NIM Vision Language Model to perform high-fidelity OCR 3.0"""
    api_key = config.get("nim_api_key")
    base_url = config.get("nim_base_url", "https://integrate.api.nvidia.com/v1")
    model_name = config.get("nim_vlm_model", "meta/llama-3.2-11b-vision-instruct")
    
    if not api_key or api_key == "YOUR_NVIDIA_NIM_API_KEY_HERE":
        import os
        api_key = os.environ.get("NVIDIA_API_KEY") or os.environ.get("NIM_API_KEY")
        
    if not api_key:
        raise ValueError("NVIDIA NIM API key is missing or not configured in settings.json or environment variables.")
        
    client = OpenAI(
        base_url=base_url,
        api_key=api_key
    )
    
    from io import BytesIO
    from PIL import Image
    
    img = Image.open(image_path).convert("RGB")
    buffered = BytesIO()
    img.save(buffered, format="JPEG", quality=85)
    base64_image = base64.b64encode(buffered.getvalue()).decode("utf-8")
        
    import time
    max_retries = 3
    for attempt in range(max_retries):
        try:
            response = client.chat.completions.create(
                model=model_name,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    "You are a professional OCR engine. Extract all readable text (dialogue, narration bubbles, sound effects) "
                                    "from this comic/manhwa panel. Maintain natural reading order. Output ONLY the extracted text "
                                    "as a simple plain text transcript. Do not include any descriptions, panel descriptions, notes, or markdown formatting."
                                )
                            },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/jpeg;base64,{base64_image}"
                                }
                            }
                        ]
                    }
                ],
                max_tokens=512,
                temperature=0.2,
                timeout=30.0
            )
            return response.choices[0].message.content.strip()
        except Exception as e:
            if attempt == max_retries - 1:
                raise e
            print(f"\n[AGENT 1] API call failed ({e}). Retrying in 5 seconds (attempt {attempt + 2}/{max_retries})...")
            time.sleep(5)

def run(pdf_path: str, output_dir: str = "workspace/panels", ocr_output: str = "workspace/ocr_raw.txt"):
    print("[AGENT 1] Starting PDF extraction...")
    
    os.makedirs(output_dir, exist_ok=True)
    doc = fitz.open(pdf_path)
    config = load_config()
    
    ocr_engine = config.get("ocr_engine", "easyocr")
    print(f"[AGENT 1] Configured OCR Engine: {ocr_engine}")
    
    reader = None
    if ocr_engine == "easyocr":
        import easyocr
        try:
            print("[AGENT 1] Initializing EasyOCR reader with GPU support...")
            reader = easyocr.Reader(['en'], gpu=True, verbose=False)
        except Exception as e:
            print(f"[AGENT 1] GPU EasyOCR Reader initialization failed ({e}). Falling back to CPU...")
            reader = easyocr.Reader(['en'], gpu=False, verbose=False)
            
    all_text = []
    panel_paths = []
    
    for page_num in tqdm(range(len(doc)), desc="Extracting panels"):
        page = doc[page_num]
        
        # Render page as image (DPI can be configured; default to 150 for memory efficiency)
        dpi = config.get("pdf_dpi", 150)
        mat = fitz.Matrix(dpi / 72, dpi / 72)
        pix = page.get_pixmap(matrix=mat)
        
        panel_name = f"panel_{str(page_num + 1).zfill(3)}.png"
        panel_path = os.path.join(output_dir, panel_name)
        pix.save(panel_path)
        panel_paths.append(panel_path)
        
        page_text = ""
        if ocr_engine == "nvidia-vision":
            try:
                page_text = extract_text_with_vlm(panel_path, config)
            except Exception as e:
                print(f"\n[AGENT 1] Error during NIM VLM OCR on panel {page_num + 1}: {e}")
                print("[AGENT 1] Skipping this panel text...")
        else:
            # EasyOCR extraction
            results = reader.readtext(panel_path, detail=0)
            page_text = " ".join(results).strip()
        
        if page_text:
            all_text.append(f"[PANEL {page_num + 1}] {page_text}")
            
    # Save raw OCR dump
    with open(ocr_output, "w", encoding="utf-8") as f:
        f.write("\n".join(all_text))
        
    print(f"[AGENT 1] Extracted {len(doc)} panels → {output_dir}")
    print(f"[AGENT 1] OCR saved → {ocr_output}")
    doc.close()
    return panel_paths, ocr_output

if __name__ == "__main__":
    run("input/source.pdf")
