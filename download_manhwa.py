import os
import requests
import argparse
from PIL import Image

def download_chapter(url_template, num_panels, output_dir, compile_pdf=None):
    print("==================================================")
    print(f"  DOWNLOADING MANHWA: {num_panels} pages")
    print(f"  Source: {url_template}")
    print("==================================================")
    
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://www.mgeko.cc/"
    }
    
    os.makedirs(output_dir, exist_ok=True)
    downloaded_images = []
    
    for i in range(1, num_panels + 1):
        url = url_template.format(i)
        print(f"Downloading page {i}/{num_panels}...")
        
        try:
            response = requests.get(url, headers=headers, timeout=15)
            if response.status_code == 200:
                img_path = os.path.join(output_dir, f"page_{str(i).zfill(3)}.jpg")
                with open(img_path, "wb") as f:
                    f.write(response.content)
                downloaded_images.append(img_path)
            else:
                print(f"ERROR: Failed to download page {i} (Status {response.status_code})")
        except Exception as e:
            print(f"Exception downloading page {i}: {e}")
            
    if not downloaded_images:
        print("ERROR: No pages downloaded successfully.")
        return False
        
    print(f"\nSUCCESS: Downloaded {len(downloaded_images)} pages to {output_dir}")
    
    if compile_pdf:
        print(f"Compiling into PDF: {compile_pdf}...")
        pil_images = []
        for path in downloaded_images:
            try:
                img = Image.open(path).convert("RGB")
                pil_images.append(img)
            except Exception as e:
                print(f"Error loading image {path}: {e}")
                
        if pil_images:
            os.makedirs(os.path.dirname(compile_pdf), exist_ok=True)
            pil_images[0].save(compile_pdf, save_all=True, append_images=pil_images[1:])
            print(f"Saved compiled PDF to {compile_pdf}")
            
    return True

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Download manhwa pages")
    parser.add_argument("--url-template", default="https://imgsrv4.com/mg2/cdn_mangaraw/martial-streamer/chapter-1/{}.jpg", help="URL template with {} for page index")
    parser.add_argument("--pages", type=int, default=24, help="Number of pages to download")
    parser.add_argument("--output-dir", default="workspace/scraped", help="Output directory")
    parser.add_argument("--pdf", default=None, help="Optional PDF path to compile pages into")
    args = parser.parse_args()
    
    download_chapter(args.url_template, args.pages, args.output_dir, args.pdf)
