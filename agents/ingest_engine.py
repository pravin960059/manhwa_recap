"""
Drop-Folder Import & Page Ledger Engine for Manhwa Recap Pipeline.
Implements Section 4 (Page Ledger) and Section 5 (Ingestion) of the
Page Coverage and Screen Content Plan (Nov 25, 2026).

Features:
- Supports image folders, .cbz archives, and .pdf files (via PyMuPDF / fitz).
- Natural numeric sorting (page 2 before page 10).
- Full image decoding check (detects truncated/corrupt files).
- Alpha flattening onto white + WebP-to-PNG working copies (originals untouched).
- Perceptual hash (dHash) computation for duplicate & boilerplate detection.
- Writes every imported page to the SQLite `pages` ledger (never deleted).
- Idempotent re-import by chapter source_hash.
"""

import os
import re
import zipfile
import hashlib
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, asdict

import numpy as np
from PIL import Image

from agents.unified_database import get_db_connection, compute_hash, DEFAULT_DB_PATH

log = logging.getLogger("ingest_engine")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def natural_page_number(filename: str) -> Tuple[int, str]:
    """
    Extracts numeric page index for natural sorting so page 2 < page 10.
    Falls back to (10**9, filename.lower()) if no number is present.
    """
    stem = Path(filename).stem
    # Prefer explicit 'page N' or trailing digits
    m = re.search(r'(?:page|p|pg)?[-_\s]*(\d+)', stem, re.IGNORECASE)
    if m:
        # Use the last number group if multiple (e.g. ch01_page_007 -> 7)
        nums = re.findall(r'\d+', stem)
        return (int(nums[-1]), stem.lower())
    return (10**9, stem.lower())


def compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
    """Computes a 64-bit difference perceptual hash (hex string) for an image."""
    gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = np.asarray(gray, dtype=np.int16)
    diff = pixels[:, 1:] > pixels[:, :-1]
    bits = 0
    for bit in diff.flatten():
        bits = (bits << 1) | int(bit)
    return f"{bits:0{hash_size * hash_size // 4}x}"


def hamming_distance_hex(h1: str, h2: str) -> int:
    """Hamming distance between two equal-length hex perceptual hashes."""
    if not h1 or not h2 or len(h1) != len(h2):
        return 64
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


@dataclass
class IngestResult:
    chapter_id: str
    series: str
    chapter_number: int
    import_method: str
    source_hash: str
    page_count: int
    expected_pages: int
    missing_page_numbers: List[int]
    pages: List[Dict[str, Any]]
    cached: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ChapterIngester:
    """
    Imports chapter pages from a drop-folder, CBZ, or PDF into the SQLite page ledger.
    """
    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path

    def _extract_archive_if_needed(self, source_path: str, extract_dir: str) -> Tuple[List[str], str]:
        """Returns (raw_image_paths, import_method)."""
        os.makedirs(extract_dir, exist_ok=True)
        p = Path(source_path)

        if p.is_dir():
            files = [
                str(f) for f in p.iterdir()
                if f.is_file() and f.suffix.lower() in IMAGE_EXTS
            ]
            return sorted(files, key=lambda x: natural_page_number(os.path.basename(x))), "drop_folder"

        ext = p.suffix.lower()
        if ext == ".cbz":
            extracted = []
            with zipfile.ZipFile(source_path, "r") as zf:
                for member in zf.namelist():
                    if Path(member).suffix.lower() in IMAGE_EXTS and not member.startswith("__MACOSX"):
                        out_name = os.path.basename(member)
                        if not out_name:
                            continue
                        dest = os.path.join(extract_dir, out_name)
                        with zf.open(member) as src, open(dest, "wb") as dst:
                            dst.write(src.read())
                        extracted.append(dest)
            return sorted(extracted, key=lambda x: natural_page_number(os.path.basename(x))), "cbz"

        if ext == ".pdf":
            import fitz  # PyMuPDF
            doc = fitz.open(source_path)
            extracted = []
            for idx, page in enumerate(doc, start=1):
                pix = page.get_pixmap(dpi=150)
                dest = os.path.join(extract_dir, f"page_{idx:04d}.png")
                pix.save(dest)
                extracted.append(dest)
            doc.close()
            return extracted, "pdf"

        raise ValueError(f"Unsupported import source: {source_path}")

    def _decode_and_prepare_png(self, src_path: str, dst_png_path: str) -> Tuple[int, int, str]:
        """
        Fully decodes image, flattens alpha onto white, saves working PNG copy,
        and returns (width, height, dhash).
        """
        with Image.open(src_path) as im:
            im.load()  # Force full decode to catch truncated files
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                rgb = bg
            else:
                rgb = im.convert("RGB")

            w, h = rgb.size
            phash = compute_dhash(rgb)
            os.makedirs(os.path.dirname(dst_png_path), exist_ok=True)
            rgb.save(dst_png_path, format="PNG")
            return w, h, phash

    def ingest(
        self,
        series: str,
        chapter_number: int,
        source_path: str,
        working_dir: str,
        expected_pages: Optional[int] = None,
        allow_incomplete: bool = False
    ) -> IngestResult:
        """
        Imports all pages for a chapter into SQLite `chapters` and `pages` ledger.
        """
        chapter_id = f"{series}_ch{chapter_number}"
        extract_dir = os.path.join(working_dir, "_extracted")
        png_dir = os.path.join(working_dir, "working_pages")
        os.makedirs(png_dir, exist_ok=True)

        raw_files, import_method = self._extract_archive_if_needed(source_path, extract_dir)
        if not raw_files:
            raise FileNotFoundError(f"No readable page images found in {source_path}")

        # Check completeness from numeric labels if present
        parsed_nums = [natural_page_number(os.path.basename(f))[0] for f in raw_files]
        valid_nums = [n for n in parsed_nums if n < 10**9]
        inferred_expected = expected_pages or (max(valid_nums) if valid_nums else len(raw_files))
        missing_nums: List[int] = []
        if valid_nums and len(set(valid_nums)) == len(valid_nums):
            # Check contiguous 1..inferred_expected (or 0.. if 0-indexed)
            start_num = 0 if 0 in valid_nums else 1
            expected_set = set(range(start_num, inferred_expected + 1))
            missing_nums = sorted(expected_set - set(valid_nums))

        if missing_nums and not allow_incomplete:
            raise ValueError(
                f"Incomplete chapter import for {chapter_id}: missing page numbers {missing_nums} "
                f"(found {len(raw_files)} of {inferred_expected})"
            )

        # Compute stable source hash over raw files
        hasher = hashlib.sha256()
        for fpath in raw_files:
            with open(fpath, "rb") as f:
                hasher.update(f.read())
        source_hash = hasher.hexdigest()

        # Idempotency check
        conn = get_db_connection(self.db_path)
        existing_ch = conn.execute(
            "SELECT source_hash, expected_pages FROM chapters WHERE id = ?", (chapter_id,)
        ).fetchone()
        existing_pages = conn.execute(
            "SELECT * FROM pages WHERE chapter_id = ? ORDER BY idx ASC", (chapter_id,)
        ).fetchall()

        if (
            existing_ch
            and existing_ch["source_hash"] == source_hash
            and len(existing_pages) == len(raw_files)
            and all(r["working_path"] and os.path.exists(r["working_path"]) for r in existing_pages)
        ):
            conn.close()
            return IngestResult(
                chapter_id=chapter_id,
                series=series,
                chapter_number=chapter_number,
                import_method=import_method,
                source_hash=source_hash,
                page_count=len(existing_pages),
                expected_pages=inferred_expected,
                missing_page_numbers=missing_nums,
                pages=[dict(r) for r in existing_pages],
                cached=True
            )

        # Decode every page and compute metrics
        page_rows: List[Dict[str, Any]] = []
        widths: List[int] = []

        for idx, src_file in enumerate(raw_files, start=1):
            working_png = os.path.join(png_dir, f"page_{idx:04d}.png")
            w, h, phash = self._decode_and_prepare_png(src_file, working_png)
            widths.append(w)
            page_id = f"{chapter_id}_p{idx:04d}"
            page_rows.append({
                "id": page_id,
                "chapter_id": chapter_id,
                "idx": idx,
                "path": os.path.abspath(src_file),
                "working_path": os.path.abspath(working_png),
                "width": w,
                "height": h,
                "phash": phash,
                "kind": "unknown",
                "kind_conf": 0.0,
                "decided_by": "auto",
                "reason": ""
            })

        median_w = int(np.median(widths)) if widths else 0

        # Persist chapter + page ledger atomically
        conn.execute("""
            INSERT OR REPLACE INTO chapters
            (id, series, number, source_hash, width_px, import_method, expected_pages, status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'running', CURRENT_TIMESTAMP)
        """, (chapter_id, series, chapter_number, source_hash, median_w, import_method, inferred_expected))

        conn.execute("DELETE FROM pages WHERE chapter_id = ?", (chapter_id,))
        for r in page_rows:
            conn.execute("""
                INSERT INTO pages
                (id, chapter_id, idx, path, working_path, width, height, phash, kind, kind_conf, decided_by, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                r["id"], r["chapter_id"], r["idx"], r["path"], r["working_path"],
                r["width"], r["height"], r["phash"], r["kind"], r["kind_conf"],
                r["decided_by"], r["reason"]
            ))

        conn.commit()
        conn.close()

        log.info(
            f"Ingested {len(page_rows)} pages for {chapter_id} via {import_method} "
            f"(median width: {median_w}px, hash: {source_hash[:10]})"
        )
        return IngestResult(
            chapter_id=chapter_id,
            series=series,
            chapter_number=chapter_number,
            import_method=import_method,
            source_hash=source_hash,
            page_count=len(page_rows),
            expected_pages=inferred_expected,
            missing_page_numbers=missing_nums,
            pages=page_rows,
            cached=False
        )
