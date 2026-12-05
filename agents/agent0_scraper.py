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
import fitz
from fake_useragent import UserAgent
from agents.common import get_workspace_dir, get_logger

log = get_logger("agent0")

def discover_chapters(start_url, max_chapters=20):
    chapters = []
    ch_num = extract_chapter_number(start_url)
    match = re.search(r'(chapter[-_/])(\d+)', start_url.lower())
    
    if match:
        prefix = start_url[:match.start(2)]
        suffix = start_url[match.end(2):]
        # Generate chapters up to max_chapters
        for i in range(ch_num, max_chapters + 1):
            chapters.append({"num": i, "url": f"{prefix}{i}{suffix}"})
    else:
        chapters.append({"num": ch_num, "url": start_url})
        
    return chapters

def chapters_in_range(start_url, from_ch, to_ch):
    """Build an explicit list of {num, url} for chapters from_ch..to_ch (inclusive)
    by templating the chapter number in start_url. Falls back to base_url/chapter/N if
    no chapter token is found in the URL."""
    from_ch, to_ch = int(from_ch), int(to_ch)
    if to_ch < from_ch:
        from_ch, to_ch = to_ch, from_ch
    start_url_clean = start_url.rstrip("/")
    match = re.search(r'(chapter[-_/])(\d+)', start_url_clean.lower())
    if not match:
        return [{"num": i, "url": f"{start_url_clean}/chapter/{i}"} for i in range(from_ch, to_ch + 1)]
    prefix = start_url_clean[:match.start(2)]
    suffix = start_url_clean[match.end(2):]
    return [{"num": i, "url": f"{prefix}{i}{suffix}"} for i in range(from_ch, to_ch + 1)]


def get_session():
    session = requests.Session()
    try:
        ua = UserAgent()
        session.headers.update({"User-Agent": ua.random})
    except Exception:
        session.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
    session.headers.update({
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    return session

def extract_chapter_number(url):
    match = re.search(r'chapter[-/_](\d+)', url.lower())
    return int(match.group(1)) if match else 1

def download_page(url, session, retries=5):
    for attempt in range(retries):
        try:
            delay = 1.5 + random.random() * 1.5
            time.sleep(delay)
            resp = session.get(url, timeout=30)
            resp.raise_for_status()
            return resp
        except requests.RequestException as e:
            log.warning(f"Attempt {attempt+1}/{retries} failed for {url}: {e}")
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
    return None

SKIP_URL_PATTERNS = [
    "logo", "avatar", "icon", "social", "share", "twitter",
    "facebook", "discord", "patreon", "coin", "heart",
    "bookmark", "menu", "hamburger", "arrow", "prev",
    "next", "home", "search", "ad-", "banner", "sponsor",
    "rating", "vote", "comment", "reply", "profile",
]

SKIP_ALT_PATTERNS = [
    "logo", "icon", "avatar", "ad", "sponsor", "profile",
    "menu", "share", "thumbnail", "banner",
]

SKIP_CLASS_PATTERNS = [
    "logo", "icon", "avatar", "nav-", "ad-", "social",
    "sidebar", "footer", "header", "menu", "banner",
]


def _is_story_image(img):
    src = (img.get("src") or img.get("data-src") or "").lower()
    alt = (img.get("alt") or "").lower()
    cls = " ".join(img.get("class", [])).lower() if img.get("class") else ""

    if any(p in src for p in SKIP_URL_PATTERNS):
        return False
    if any(p in alt for p in SKIP_ALT_PATTERNS):
        return False
    if any(p in cls for p in SKIP_CLASS_PATTERNS):
        return False
    width = img.get("width")
    if width and width.isdigit() and int(width) < 200:
        return False

    return True


def scrape_url(url, output_dir, series_name="unknown"):
    os.makedirs(output_dir, exist_ok=True)
    session = get_session()
    log.info(f"Scraping URL: {url}")

    resp = download_page(url, session)
    if not resp:
        log.error(f"Failed to fetch {url} after retries")
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    img_tags = soup.select("#chapter-reader img") or soup.select(".reader-images img") or soup.select("img[src*='chapter']") or soup.select("img[src*='cdn_mangaraw']")

    if not img_tags:
        img_tags = soup.find_all("img")
        img_tags = [img for img in img_tags if img.get("src") or img.get("data-src")]
        img_tags = [img for img in img_tags if any(k in (img.get("src") or img.get("data-src") or "").lower() for k in ["chapter", "cdn_mangaraw", "upload", "page"])]

    if not img_tags:
        # Fallback to mgeko mirror if primary URL failed to provide images
        ch_num = extract_chapter_number(url)
        slug = re.sub(r'[^a-z0-9]+', '-', series_name.lower()).strip('-')
        fallback_url = f"https://www.mgeko.cc/reader/en/{slug}-chapter-{ch_num}/"
        log.warning(f"No story images found on primary URL. Trying fallback mirror: {fallback_url}")
        resp_fb = download_page(fallback_url, session)
        if resp_fb:
            soup_fb = BeautifulSoup(resp_fb.text, "html.parser")
            img_tags = [img for img in soup_fb.find_all("img") if any(k in (img.get("src") or img.get("data-src") or "").lower() for k in ["chapter", "cdn_mangaraw", "upload"])]
            if img_tags:
                url = fallback_url

    if not img_tags:
        log.error(f"No images found on {url}")
        return []

    story_images = [img for img in img_tags if _is_story_image(img)]
    skipped = len(img_tags) - len(story_images)
    if skipped:
        log.info(f"Skipped {skipped} non-story images (ads, icons, nav)")

    paths = []
    for i, img in enumerate(story_images):
        src = img.get("src") or img.get("data-src")
        if not src:
            continue
        img_url = urljoin(url, src)
        if not img_url.startswith("http"):
            continue

        ext = os.path.splitext(img_url)[1].split("?")[0] or ".jpg"
        fname = f"page_{i+1:04d}{ext}"
        fpath = os.path.join(output_dir, fname)

        try:
            img_resp = session.get(img_url, timeout=30)
            img_resp.raise_for_status()
            with open(fpath, "wb") as f:
                f.write(img_resp.content)
            paths.append(fpath)
            log.debug(f"Downloaded {fname}")
        except Exception as e:
            log.warning(f"Failed to download {img_url}: {e}")

    ch_num = extract_chapter_number(url)
    meta = {
        "series_name": series_name,
        "chapter_number": ch_num,
        "chapter_title": f"Chapter {ch_num}",
        "source_type": "url",
        "page_count": len(paths),
        "scraped_at": datetime.now().isoformat()
    }
    with open(os.path.join(output_dir, "chapter_meta.json"), "w") as f:
        json.dump(meta, f, indent=2)

    log.info(f"Downloaded {len(paths)} pages -> {output_dir}")
    return paths

def scrape_pdf(pdf_path, output_dir, series_name="unknown"):
    os.makedirs(output_dir, exist_ok=True)
    log.info(f"Extracting PDF: {pdf_path}")

    doc = fitz.open(pdf_path)
    paths = []
    for page_num in range(len(doc)):
        page = doc[page_num]
        mat = fitz.Matrix(300 / 72, 300 / 72)
        pix = page.get_pixmap(matrix=mat)
        fname = f"page_{page_num+1:04d}.png"
        fpath = os.path.join(output_dir, fname)
        pix.save(fpath)
        paths.append(fpath)
        log.debug(f"Rendered page {page_num+1}")

    meta = {
        "series_name": series_name,
        "chapter_number": 1,
        "chapter_title": "Chapter 1",
        "source_type": "pdf",
        "page_count": len(paths),
        "scraped_at": datetime.now().isoformat()
    }
    with open(os.path.join(output_dir, "chapter_meta.json"), "w") as f:
        json.dump(meta, f, indent=2)

    log.info(f"Extracted {len(paths)} pages from PDF -> {output_dir}")
    doc.close()
    return paths

def run(source, source_type, series_name, output_dir):
    if source_type == "url":
        return scrape_url(source, output_dir, series_name)
    elif source_type == "pdf":
        return scrape_pdf(source, output_dir, series_name)
    else:
        log.error(f"Unknown source type: {source_type}")
        return []

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=["url", "pdf"], required=True)
    parser.add_argument("--url", help="URL to scrape")
    parser.add_argument("--pdf", help="PDF file path")
    parser.add_argument("--series", default="unknown")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    src = args.url if args.source == "url" else args.pdf
    if not src:
        parser.error("--url or --pdf required")
    run(src, args.source, args.series, args.output)
