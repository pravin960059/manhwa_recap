"""
Downloads manga panels from mgeko reader and compiles them to a single PDF.
"""

import os
import requests
from PIL import Image
from io import BytesIO

def download_chapter():
    print("==================================================")
    print("  DOWNLOADING MANHWA: MARTIAL STREAMER CHAPTER 1")
    print("==================================================")
    
    base_url = "https://imgsrv4.com/mg2/cdn_mangaraw/martial-streamer/chapter-1/{}.jpg"
    num_panels = 24
    
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://www.mgeko.cc/"
    }
    
    os.makedirs("input", exist_ok=True)
    temp_dir = "workspace/temp_download"
    os.makedirs(temp_dir, exist_ok=True)
    
    downloaded_images = []
    
    for i in range(1, num_panels + 1):
        url = base_url.format(i)
        print(f"Downloading panel {i}/{num_panels}...")
        
        response = requests.get(url, headers=headers)
        if response.status_code == 200:
            img_data = response.content
            img_path = os.path.join(temp_dir, f"panel_{str(i).zfill(3)}.jpg")
            with open(img_path, "wb") as f:
                f.write(img_data)
            downloaded_images.append(img_path)
        else:
            print(f"ERROR: Failed to download panel {i} (HTTP Status {response.status_code})")
            
    if not downloaded_images:
        print("ERROR: No panels downloaded successfully.")
        return
        
    print("\nCompiling panels into a single PDF...")
    pdf_path = "input/source.pdf"
    
    pil_images = []
    for path in downloaded_images:
        try:
            img = Image.open(path).convert("RGB")
            pil_images.append(img)
        except Exception as e:
            print(f"Error loading image {path}: {e}")
            
    if pil_images:
        # Save all panels into a single PDF
        pil_images[0].save(pdf_path, save_all=True, append_images=pil_images[1:])
        print(f"SUCCESS: Saved compiled manhwa chapter to {pdf_path}")
    else:
        print("ERROR: Failed to load any images for PDF compile.")
        
    # Clean up temp folder
    import shutil
    try:
        shutil.rmtree(temp_dir)
        print("Cleaned up temporary download folder.")
    except Exception as e:
        print(f"Warning: Failed to clean up temporary folder: {e}")
        
    print("==================================================")

if __name__ == "__main__":
    download_chapter()
