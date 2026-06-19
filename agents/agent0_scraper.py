"""
AGENT 0: Web Manhwa Scraper & Ingestor - v2
- Extracts panel images from URLs or PDFs
- Uses PyMuPDF for PDFs and BeautifulSoup + FakeUserAgent for URLs
- Generates `chapter_meta.json` with chapter metadata
"""

import os
import re
import json
import argparse
import time
import random
import requests
from datetime import datetime
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
import fitz  # PyMuPDF
from fake_useragent import UserAgent

from agents.common import get_workspace_dir

def discover_chapters(start_url: str) -> list:
    """Basic auto-discovery for sequential URLs based on start_url."""
    # For testing, we just return the start URL and the next sequential chapter if possible
    chapters = []
    ch_num = extract_chapter_number(start_url)
    chapters.append({"num": ch_num, "url": start_url})
    
    match = re.search(r'(chapter[-_/])(\d+)', start_url.lower())
    if match:
        prefix = start_url[:match.start(2)]
        suffix = start_url[match.end(2):]
        chapters.append({"num": ch_num + 1, "url": f"{prefix}{ch_num+1}{suffix}"})
        
    return chapters



def get_session() -> requests.Session:
    session = requests.Session()
    ua = UserAgent()
    session.headers.update({
        "User-Agent": ua.random,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    return session


KNOWN_PANEL_CLASSES = [
    "_images", "image", "panel", "panels", "manhwa-image", 
    "chapter-images", "img", "manga-img", "reader-img",
]

KNOWN_CHAPTER_URL_KEYWORDS = ["/chapter-", "/ch/", "chapter-", "-ch-", "/c"]


def extract_pdf_to_images(pdf_path: str, output_dir: str, dpi: int = 300) -> list:
    os.makedirs(output_dir, exist_ok=True)
    doc = fitz.open(pdf_path)
    image_paths = []
    for page_idx in range(len(doc)):
        page = doc.load_page(page_idx)
        mat = fitz.Matrix(dpi / 72, dpi / 72)
        pix = page.get_pixmap(matrix=mat)
        image_path = os.path.join(output_dir, f"page_{page_idx + 1:04d}.png")
        pix.save(image_path)
        image_paths.append(image_path)
    doc.close()
    return image_paths


def _looks_like_chapter_url(url: str) -> bool:
    path = urlparse(url).path.lower()
    return any(kw in path for kw in KNOWN_CHAPTER_URL_KEYWORDS)


def _is_likely_image_url(url: str) -> bool:
    if not url:
        return False
    parsed = urlparse(url)
    path = parsed.path.lower()
    if not re.search(r"\.(jpg|jpeg|png|gif|webp)($|\?)", path):
        return False
    hostname = parsed.hostname or ""
    cdn_hosts = ["cdn", "imgur", "rcom", "read", "storage", "img", "cloudinary", "s3", "static", "abyssrift"]
    if any(host in hostname for host in cdn_hosts):
        return True
    basename = os.path.basename(parsed.path).lower()
    digit_tokens = re.findall(r"\d+", basename)
    return len(digit_tokens) >= 2


def _clean_img_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.query:
        return url.split("?")[0]
    return url


def extract_panel_image_urls(chapter_url: str) -> list:
    session = get_session()
    retries = 5
    for attempt in range(retries):
        try:
            time.sleep(random.uniform(1.5, 3.0)) # Randomized delay
            resp = session.get(chapter_url, timeout=30)
            resp.raise_for_status()
            break
        except requests.RequestException as exc:
            print(f"[AGENT 0] Fetch attempt {attempt+1}/{retries} failed: {exc}")
            if attempt == retries - 1:
                return []
            time.sleep(2 ** attempt) # Exponential backoff
            
    soup = BeautifulSoup(resp.text, "html.parser")
    image_set = set()
    for div in soup.find_all("div", class_=True):
        classes = " ".join(div.get("class", []))
        for kw in KNOWN_PANEL_CLASSES:
            if kw in classes:
                for img in div.find_all("img", src=True):
                    src = urljoin(chapter_url, img["src"])
                    if _is_likely_image_url(src):
                        image_set.add(_clean_img_url(src))
                break
    if len(image_set) >= 2:
        return sorted(image_set)
    generic_img_tags = []
    for img in soup.find_all("img", src=True):
        src = urljoin(chapter_url, img["src"])
        if _is_likely_image_url(src):
            generic_img_tags.append(_clean_img_url(src))
    return generic_img_tags


def download_chapter_images(chapter_url: str, output_dir: str) -> list:
    os.makedirs(output_dir, exist_ok=True)
    image_urls = extract_panel_image_urls(chapter_url)
    saved = []
    session = get_session()
    for idx, img_url in enumerate(image_urls, 1):
        filename = os.path.join(output_dir, f"panel_{idx:04d}.jpg")
        if os.path.exists(filename):
            saved.append(filename)
            continue
        for attempt in range(3):
            try:
                resp = session.get(img_url, timeout=30)
                resp.raise_for_status()
                with open(filename, "wb") as f:
                    f.write(resp.content)
                saved.append(filename)
                print(f"[AGENT 0] Saved panel {idx}/{len(image_urls)}: {filename}")
                break
            except requests.RequestException as exc:
                print(f"[AGENT 0] Failed to download {img_url} (attempt {attempt+1}/3): {exc}")
                time.sleep(2 ** attempt)
        time.sleep(random.uniform(0.5, 1.5))
    return saved


def _chapter_slug(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path.strip("/").replace("/", "_")
    path = re.sub(r"[^a-zA-Z0-9_-]", "_", path)
    return path or urlparse(url).netloc


def extract_chapter_number(text: str) -> int:
    match = re.search(r'(?:chapter|ch)[^\d]*(\d+)', text.lower())
    if match:
        return int(match.group(1))
    return 1


def generate_metadata(series_name, ch_num, source_type, page_count, output_dir):
    meta = {
        "series_name": series_name,
        "chapter_number": ch_num,
        "chapter_title": f"Chapter {ch_num}",
        "source_type": source_type,
        "page_count": page_count,
        "scraped_at": datetime.now().isoformat()
    }
    with open(os.path.join(output_dir, "chapter_meta.json"), "w") as f:
        json.dump(meta, f, indent=2)
    print(f"[AGENT 0] Saved chapter_meta.json with {page_count} pages.")


def main():
    parser = argparse.ArgumentParser(description="AGENT 0: Scraper & Ingestor v2")
    parser.add_argument("--source", type=str, choices=["url", "pdf"], required=True, help="Input source type")
    parser.add_argument("--url", type=str, help="Chapter URL")
    parser.add_argument("--pdf", type=str, help="Path to PDF")
    parser.add_argument("--series", type=str, default="Unknown Series", help="Series Name")
    parser.add_argument("--output", type=str, help="Output directory")
    args = parser.parse_args()

    if args.source == "pdf":
        if not args.pdf:
            print("Error: --pdf required when --source is pdf")
            return
        ch_num = extract_chapter_number(os.path.basename(args.pdf))
        out = args.output or os.path.join(get_workspace_dir(), "projects", args.series, f"chapter_{ch_num}", "scraped_images")
        print(f"[AGENT 0] Extracting PDF pages from {args.pdf} -> {out}")
        paths = extract_pdf_to_images(args.pdf, out, dpi=300)
        generate_metadata(args.series, ch_num, "pdf", len(paths), os.path.dirname(out))
        print(f"[AGENT 0] Extracted {len(paths)} pages.")

    elif args.source == "url":
        if not args.url:
            print("Error: --url required when --source is url")
            return
        ch_num = extract_chapter_number(args.url)
        out = args.output or os.path.join(get_workspace_dir(), "projects", args.series, f"chapter_{ch_num}", "scraped_images")
        print(f"[AGENT 0] Scraping chapter page {args.url}")
        saved = download_chapter_images(args.url, out)
        generate_metadata(args.series, ch_num, "url", len(saved), os.path.dirname(out))
        print(f"[AGENT 0] Done. Saved {len(saved)} image(s) to {out}")


if __name__ == "__main__":
    main()
