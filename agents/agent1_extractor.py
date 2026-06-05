"""
AGENT 1: PDF Panel Extractor + OCR
- Renders each PDF page as high-res PNG
- Runs EasyOCR on each panel
- Outputs: workspace/panels/*.png + workspace/ocr_raw.txt
"""

import fitz  # PyMuPDF
import easyocr
import os
import json
from pathlib import Path
from tqdm import tqdm

def run(pdf_path: str, output_dir: str = "workspace/panels", ocr_output: str = "workspace/ocr_raw.txt"):
    print("[AGENT 1] Starting PDF extraction...")
    
    os.makedirs(output_dir, exist_ok=True)
    doc = fitz.open(pdf_path)
    
    # Robust easyocr reader initialization
    try:
        print("[AGENT 1] Initializing EasyOCR reader with GPU support...")
        reader = easyocr.Reader(['en'], gpu=True)
    except Exception as e:
        print(f"[AGENT 1] GPU EasyOCR Reader initialization failed ({e}). Falling back to CPU...")
        reader = easyocr.Reader(['en'], gpu=False)
    
    all_text = []
    panel_paths = []
    
    for page_num in tqdm(range(len(doc)), desc="Extracting panels"):
        page = doc[page_num]
        
        # Render at 300 DPI for sharp 1080p output
        mat = fitz.Matrix(300 / 72, 300 / 72)
        pix = page.get_pixmap(matrix=mat)
        
        panel_name = f"panel_{str(page_num + 1).zfill(3)}.png"
        panel_path = os.path.join(output_dir, panel_name)
        pix.save(panel_path)
        panel_paths.append(panel_path)
        
        # OCR: extract all text from this panel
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
