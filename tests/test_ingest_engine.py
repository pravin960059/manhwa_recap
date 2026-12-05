"""
Unit tests for Phase 1: Drop-Folder Ingest & Page Ledger (agents/ingest_engine.py).
"""

import os
import zipfile
import shutil
import tempfile
import pytest
from PIL import Image

from agents.unified_database import init_registry, get_db_connection
from agents.ingest_engine import ChapterIngester, natural_page_number, hamming_distance_hex


@pytest.fixture
def ingest_env():
    temp_dir = tempfile.mkdtemp()
    db_path = os.path.join(temp_dir, "ingest_test.db")
    init_registry(db_path=db_path)
    yield {"dir": temp_dir, "db": db_path}
    shutil.rmtree(temp_dir, ignore_errors=True)


def test_natural_page_sorting():
    names = ["page_10.webp", "page_2.webp", "page_1.webp", "page_13.webp"]
    sorted_names = sorted(names, key=natural_page_number)
    assert sorted_names == ["page_1.webp", "page_2.webp", "page_10.webp", "page_13.webp"]


def test_drop_folder_ingest_webp_alpha_and_idempotency(ingest_env):
    temp_dir = ingest_env["dir"]
    db_path = ingest_env["db"]
    drop_dir = os.path.join(temp_dir, "drop")
    work_dir = os.path.join(temp_dir, "work")
    os.makedirs(drop_dir)

    # Create 3 pages out of lexical order (1, 2, 10 -> wait: test contiguous 1, 2, 3)
    for i in (1, 2, 3):
        img = Image.new("RGBA", (800, 1200), (200, 100 + i * 20, 50, 128))
        img.save(os.path.join(drop_dir, f"page_{i}.webp"), format="WEBP")

    ingester = ChapterIngester(db_path=db_path)
    res1 = ingester.ingest("TestSeries", 0, drop_dir, work_dir)
    assert res1.cached is False
    assert res1.page_count == 3
    assert res1.expected_pages == 3
    assert res1.missing_page_numbers == []
    assert res1.import_method == "drop_folder"

    # Verify PNG working copies exist and are RGB (alpha flattened)
    for p in res1.pages:
        assert os.path.exists(p["working_path"])
        with Image.open(p["working_path"]) as im:
            assert im.mode == "RGB"
            assert im.size == (800, 1200)

    # Verify idempotent re-import
    res2 = ingester.ingest("TestSeries", 0, drop_dir, work_dir)
    assert res2.cached is True
    assert res2.page_count == 3


def test_incomplete_chapter_and_corrupt_image_detection(ingest_env):
    temp_dir = ingest_env["dir"]
    db_path = ingest_env["db"]
    drop_dir = os.path.join(temp_dir, "drop_bad")
    work_dir = os.path.join(temp_dir, "work_bad")
    os.makedirs(drop_dir)

    # Missing page 2 (only 1 and 3)
    for i in (1, 3):
        Image.new("RGB", (600, 900), (255, 255, 255)).save(os.path.join(drop_dir, f"page_{i}.png"))

    ingester = ChapterIngester(db_path=db_path)
    with pytest.raises(ValueError, match="missing page numbers \\[2\\]"):
        ingester.ingest("TestSeries", 1, drop_dir, work_dir)

    # Corrupt truncated file check
    with open(os.path.join(drop_dir, "page_2.png"), "wb") as f:
        f.write(b"not a valid png")
    with pytest.raises(Exception):
        ingester.ingest("TestSeries", 1, drop_dir, work_dir)


def test_cbz_ingest(ingest_env):
    temp_dir = ingest_env["dir"]
    db_path = ingest_env["db"]
    cbz_path = os.path.join(temp_dir, "ch0.cbz")
    work_dir = os.path.join(temp_dir, "work_cbz")

    with zipfile.ZipFile(cbz_path, "w") as zf:
        for i in (1, 2):
            p = os.path.join(temp_dir, f"p_{i}.png")
            Image.new("RGB", (700, 1000), (10 * i, 20, 30)).save(p)
            zf.write(p, arcname=f"p_{i}.png")

    ingester = ChapterIngester(db_path=db_path)
    res = ingester.ingest("TestSeries", 0, cbz_path, work_dir)
    assert res.import_method == "cbz"
    assert res.page_count == 2
