"""Hybrid semantic panel search for scriptwriter context enrichment.

Bridges OCR panel data into ``observability.hybrid_search`` so the
scriptwriter can retrieve the most relevant panels for the current chapter
using BM25 + dense vector + RRF fusion + optional cross-encoder reranking.

Usage::

    from agents.hybrid_panel_search import index_ocr_panels, search_relevant_panels

    index_ocr_panels(ocr_data, series_name, chapter_num)
    results = search_relevant_panels("Kai selects Barbarian class", top_k=5)
"""
from __future__ import annotations

import os
import logging
from typing import Any, Dict, List, Optional

log = logging.getLogger("hybrid_panel_search")

# Module-level cache so panels are indexed once per series+chapter pair.
_indexed_keys: set[str] = set()
_manager_cache: dict[str, Any] = {}


def _get_manager(series_name: str) -> Any:
    """Return (and lazily create) a HybridSearchManager for *series_name*."""
    cache_key = series_name
    if cache_key in _manager_cache:
        return _manager_cache[cache_key]

    try:
        from observability.hybrid_search import HybridSearchManager  # type: ignore
    except ImportError:
        log.debug("hybrid_search not available — panel search disabled")
        return None

    index_dir = os.path.join("cache", "hybrid_search", series_name)
    manager = HybridSearchManager(index_dir)
    _manager_cache[cache_key] = manager
    return manager


def _panel_index_key(series_name: str, chapter_num: int) -> str:
    return f"{series_name}:ch{chapter_num}"


def index_ocr_panels(
    ocr_data: Dict[str, Any] | list,
    series_name: str,
    chapter_num: int,
) -> bool:
    """Index OCR panels into the hybrid search engine.

    Parameters
    ----------
    ocr_data : dict or list
        Panel data in either ``{panel_id: panel_dict}`` or list-of-dicts form
        (matching the format agent2_scriptwriter already consumes).
    series_name : str
        Series slug used to namespace the index.
    chapter_num : int
        Chapter number for doc-id scoping.

    Returns
    -------
    bool
        True if indexing succeeded, False otherwise.
    """
    key = _panel_index_key(series_name, chapter_num)
    if key in _indexed_keys:
        return True  # already indexed this chapter

    manager = _get_manager(series_name)
    if manager is None:
        return False

    # Normalise to list of panel dicts
    if isinstance(ocr_data, list):
        panels = ocr_data
    elif isinstance(ocr_data, dict):
        panels = [
            p for _, p in sorted(ocr_data.items(), key=lambda x: int(x[0]))
        ]
    else:
        log.warning("Unexpected OCR data type: %s", type(ocr_data))
        return False

    chapter_data = {
        "chapter_num": chapter_num,
        "panels": [
            {
                "panel_id": p.get("panel_id", i + 1),
                "dialogue": p.get("dialogue", ""),
                "visual_description": p.get("visual_description", ""),
                "characters_visible": p.get("characters_visible", []),
                "panel_type": p.get("panel_type", ""),
                "emotion_type": p.get("emotion_type", ""),
                "is_key_moment": p.get("is_key_moment", False),
            }
            for i, p in enumerate(panels)
        ],
    }

    try:
        manager.index_chapter(chapter_data)
        _indexed_keys.add(key)
        log.info(
            "Hybrid search indexed %d panels for %s ch%d",
            len(panels),
            series_name,
            chapter_num,
        )
        return True
    except Exception as exc:
        log.warning("Hybrid search index_chapter failed: %s", exc)
        return False


def search_relevant_panels(
    query: str,
    series_name: str,
    chapter_num: int,
    top_k: int = 8,
    character_filter: Optional[str] = None,
    rerank: bool = True,
) -> List[Dict[str, Any]]:
    """Search the panel index for panels relevant to *query*.

    Returns a list of dicts with keys:
        ``doc_id``, ``score``, ``content``, ``metadata``, ``source``
    """
    manager = _get_manager(series_name)
    if manager is None:
        return []

    try:
        results = manager.search(
            query,
            top_k=top_k,
            chapter_filter=chapter_num,
            character_filter=character_filter,
            rerank=rerank,
        )
        return [
            {
                "doc_id": r.doc_id,
                "score": round(r.score, 4),
                "content": r.content,
                "metadata": r.metadata,
                "source": r.source,
            }
            for r in results
        ]
    except Exception as exc:
        log.warning("Hybrid panel search failed: %s", exc)
        return []


def format_panel_context(results: List[Dict[str, Any]]) -> str:
    """Format search results as a context block for the scriptwriter prompt."""
    if not results:
        return ""

    lines = ["--- HYBRID PANEL SEARCH (BM25 + Dense + Rerank) ---"]
    for r in results:
        panel_id = r.get("metadata", {}).get("panel_id", "?")
        score = r.get("score", 0)
        src = r.get("source", "?")
        content = r.get("content", "")
        lines.append(f"  panel={panel_id} score={score:.3f} [{src}] {content[:120]}")
    lines.append("---")
    return "\n".join(lines)
