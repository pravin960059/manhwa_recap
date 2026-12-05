"""
Context Loader — Hybrid context loading for script generation.

Loads compact memory from SQLite (~1000 tokens) + RAG context from panel data.
Replaces raw memory dumps that were 5000+ tokens.
"""
import json
import logging
import sqlite3
import re
from typing import Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

# Story bible import
try:
    from agents.memory import load_story_bible, get_character_from_bible
    STORY_BIBLE_AVAILABLE = True
except ImportError:
    STORY_BIBLE_AVAILABLE = False
    load_story_bible = None
    get_character_from_bible = None

# Approximate token count (1 token ≈ 4 chars for English)
def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


# ============================================================
# Core Context Loader
# ============================================================

class ContextLoader:
    """
    Hybrid context loader for script generation.
    
    Loads:
    1. Compact memory from SQLite (~1000 tokens)
    2. RAG context from panel OCR data (vector search)
    
    Enforces token budget to prevent context blowout.
    """
    
    def __init__(self, db_path: str, series_id: int, 
                 token_budget: int = 1200,
                 series_name: str = None):
        """
        Args:
            db_path: Path to SQLite database
            series_id: Series ID in database
            token_budget: Maximum tokens for combined context
            series_name: Series name for story bible lookup (optional)
        """
        self.db_path = db_path
        self.series_id = series_id
        self.token_budget = token_budget
        self.series_name = series_name
        
        # Lazy-loaded
        self._conn: Optional[sqlite3.Connection] = None
        self._story_bible: Optional[dict] = None
    
    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
        return self._conn
    
    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None
    
    def load_context_for_chapter(self, chapter_num: int, 
                                  panel_ocr_data: Optional[Dict] = None,
                                  analysis: Optional[Dict] = None) -> Dict:
        """
        Load compact context for script generation.
        
        Args:
            chapter_num: Current chapter number
            panel_ocr_data: Panel OCR data dict {panel_id: {characters_visible, ...}}
            analysis: Chapter analysis from agent_think (optional)
        
        Returns:
            Dict with context components:
            - compact_memory: str (~1000 tokens)
            - rag_context: str (from vector search)
            - total_tokens: int
            - truncated: bool (True if over budget)
        """
        conn = self._get_conn()
        
        # 1. Load compact memory from SQLite
        compact_memory = self._load_compact_memory(conn, chapter_num)
        
        # 2. Build RAG query from panel OCR data (GAP 1 FIX)
        rag_query = self._build_rag_query_from_panels(
            panel_ocr_data, analysis, chapter_num
        )
        
        # 3. Load RAG context using the query
        rag_context = self._load_rag_context(conn, rag_query)
        
        # 4. Enforce token budget
        combined, truncated = self._enforce_token_budget(
            compact_memory, rag_context
        )
        
        return {
            "compact_memory": compact_memory,
            "rag_context": rag_context,
            "combined": combined,
            "total_tokens": _estimate_tokens(combined),
            "truncated": truncated,
            "rag_query": rag_query
        }
    
    # ============================================================
    # 1. Compact Memory from SQLite
    # ============================================================
    
    def _load_compact_memory(self, conn: sqlite3.Connection, 
                             chapter_num: int) -> str:
        """
        Load compact memory format (~1000 tokens).
        
        Format:
        ```
        [MEMORY: Series Name | Ch 1-50]
        
        CHARACTERS (from Story Bible):
        Arian Shirone[P,m,ch1-50] — protagonist, male, 12-year-old boy with blonde hair
        Vincent[S,m,ch1-50] — supporting, male, hunter, adoptive father
        Olina[S,f,ch1-50] — supporting, female, red-haired, adoptive mother
        
        CHARACTERS (from DB):
        Kai[P,m,ch1-50] — protagonist, male, arena fighter
        ...
        
        ACTIVE THREADS:
        - arena_arc: Kai's tournament journey [active]
        
        LAST CHAPTER (49):
        "Kai defeated Bjorn in the arena finals..."
        
        SYNOPSIS:
        A young boy discovers he has magical abilities...
        ```
        """
        parts = []
        
        # Header
        row = conn.execute(
            "SELECT name, total_chapters FROM series WHERE id = ?",
            (self.series_id,)
        ).fetchone()
        if row:
            parts.append(f"[MEMORY: {row['name']} | Ch 1-{row['total_chapters']}]")
        
        # ============================================================
        # STORY BIBLE CHARACTERS (highest priority — manual overrides)
        # ============================================================
        if self.series_name and STORY_BIBLE_AVAILABLE:
            bible = load_story_bible(self.series_name)
            if bible and bible.get("characters"):
                parts.append("\nCHARACTERS (Story Bible — USE THESE NAMES):")
                for char_name, char_info in bible["characters"].items():
                    gender = char_info.get("gender", "unknown")[0].lower()
                    role_code = char_info.get("role", "minor")[0].upper()
                    first = char_info.get("first_appearance", 1)
                    desc = char_info.get("description", "")[:80]
                    parts.append(f"  {char_name}[{role_code},{gender},ch{first}+] — {desc}")
                
                # Add alias mapping note
                aliases = bible.get("character_aliases", {})
                if aliases:
                    alias_examples = [f"'{k}' -> {v}" for k, v in list(aliases.items())[:5] if v]
                    if alias_examples:
                        parts.append(f"  Aliases: {', '.join(alias_examples)}")
        
        # ============================================================
        # DATABASE CHARACTERS (from pipeline processing)
        # ============================================================
        chars = conn.execute("""
            SELECT name, compact_key, role, gender, 
                   appearance_count, description
            FROM characters 
            WHERE series_id = ?
            ORDER BY appearance_count DESC
            LIMIT 15
        """, (self.series_id,)).fetchall()
        
        if chars:
            # Only add DB characters section if we have story bible (avoid duplicate headers)
            if not (self.series_name and STORY_BIBLE_AVAILABLE and 
                    load_story_bible(self.series_name)):
                parts.append("\nCHARACTERS:")
            else:
                parts.append("\nCHARACTERS (from DB):")
            for c in chars:
                desc = f" — {c['description']}" if c['description'] else ""
                parts.append(f"  {c['compact_key']}{desc}")
        
        # Active plot threads
        threads = conn.execute("""
            SELECT thread_id, title, status
            FROM plot_threads 
            WHERE series_id = ? AND status IN ('active', 'unresolved')
            ORDER BY last_referenced_chapter DESC
            LIMIT 5
        """, (self.series_id,)).fetchall()
        
        if threads:
            parts.append("\nACTIVE THREADS:")
            for t in threads:
                parts.append(f"  - {t['thread_id']}: {t['title']} [{t['status']}]")
        
        # Story bible plot threads (if available)
        if self.series_name and STORY_BIBLE_AVAILABLE:
            bible = load_story_bible(self.series_name)
            if bible and bible.get("plot_threads"):
                existing_ids = {t["thread_id"] for t in threads} if threads else set()
                for pt in bible["plot_threads"]:
                    if pt.get("thread_id") not in existing_ids:
                        parts.append(f"  - {pt['thread_id']}: {pt['title']} [{pt.get('status', 'active')}]")
        
        # Last chapter ending (from scripts table, stored in script_json)
        last_chapter = chapter_num - 1
        if last_chapter > 0:
            script_row = conn.execute("""
                SELECT script_json
                FROM scripts 
                WHERE chapter_id = (
                    SELECT id FROM chapters 
                    WHERE series_id = ? AND chapter_number = ?
                )
                ORDER BY version DESC
                LIMIT 1
            """, (self.series_id, last_chapter)).fetchone()
            
            if script_row and script_row['script_json']:
                try:
                    script_data = json.loads(script_row['script_json'])
                    cliffhanger = script_data.get("chapter_ending_cliffhanger", "")
                    if cliffhanger:
                        parts.append(f"\nLAST CHAPTER ({last_chapter}):")
                        parts.append(f'  "{cliffhanger}"')
                except (json.JSONDecodeError, TypeError):
                    pass
        
        # Global synopsis (truncated to ~200 tokens)
        synopsis_row = conn.execute("""
            SELECT value FROM memory_state 
            WHERE series_id = ? AND key = 'global_synopsis'
        """, (self.series_id,)).fetchone()
        
        if synopsis_row and synopsis_row['value']:
            synopsis = synopsis_row['value']
            if len(synopsis) > 800:
                synopsis = synopsis[:800] + "..."
            parts.append(f"\nSYNOPSIS:\n  {synopsis}")
        
        # Story bible synopsis (if no DB synopsis)
        if not synopsis_row and self.series_name and STORY_BIBLE_AVAILABLE:
            bible = load_story_bible(self.series_name)
            if bible and bible.get("story_summary"):
                summary = bible["story_summary"]
                if len(summary) > 800:
                    summary = summary[:800] + "..."
                parts.append(f"\nSYNOPSIS:\n  {summary}")
        
        return "\n".join(parts)
    
    # ============================================================
    # 2. Build RAG Query from Panel OCR Data (GAP 1 FIX)
    # ============================================================
    
    def _build_rag_query_from_panels(self, panel_ocr_data: Optional[Dict],
                                      analysis: Optional[Dict],
                                      chapter_num: int) -> str:
        """
        Build rich RAG query from actual panel OCR/dialogue/character data.
        
        This is the GAP 1 FIX from V3 plan — no more placeholder queries.
        
        Sources:
        1. Panel OCR data: characters_visible, dialogue, visual_description
        2. Chapter analysis: scene_breakdown, character_appearances
        3. Fallback: chapter number + series name
        
        Returns:
            Rich query string for vector search
        """
        query_parts = []
        
        # Source 1: Panel OCR data (most specific)
        if panel_ocr_data:
            characters = set()
            dialogue_fragments = []
            visual_keywords = []
            
            for panel_id, panel in panel_ocr_data.items():
                # Extract character names
                chars_visible = panel.get("characters_visible", [])
                if isinstance(chars_visible, str):
                    try:
                        chars_visible = json.loads(chars_visible)
                    except:
                        chars_visible = [chars_visible] if chars_visible else []
                
                for name in chars_visible:
                    if name and len(name) > 1:
                        characters.add(name)
                
                # Extract dialogue (first 50 chars per panel)
                dialogue = panel.get("dialogue", "") or panel.get("ocr_text", "")
                if dialogue:
                    # Take first 50 chars
                    fragment = dialogue[:50].strip()
                    if fragment:
                        dialogue_fragments.append(fragment)
                
                # Extract visual description keywords
                desc = panel.get("visual_description", "") or panel.get("vlm_description", "")
                if desc:
                    # Extract action words (simple heuristic)
                    action_words = re.findall(r'\b(fighting|running|attacking|defending|magic|spell|sword|weapon|arena|battle|chase|escape|rescue|confront|discover|reveal)\b', 
                                              desc.lower())
                    visual_keywords.extend(action_words[:3])
            
            # Build query components
            if characters:
                query_parts.append("Characters: " + ", ".join(sorted(characters)))
            
            if dialogue_fragments:
                # Take first 3 fragments
                query_parts.append("Dialogue: " + " | ".join(dialogue_fragments[:3]))
            
            if visual_keywords:
                query_parts.append("Actions: " + ", ".join(set(visual_keywords)))
        
        # Source 2: Chapter analysis (less specific)
        if analysis and not query_parts:
            if analysis.get("chapter_summary"):
                query_parts.append(analysis["chapter_summary"][:200])
            
            if analysis.get("character_appearances"):
                char_names = list(analysis["character_appearances"].keys())[:10]
                query_parts.append("Characters: " + ", ".join(char_names))
            
            if analysis.get("scene_breakdown"):
                for scene in analysis["scene_breakdown"][:3]:
                    action = scene.get("action", "")
                    if action:
                        query_parts.append(action[:100])
        
        # Fallback: chapter number + series name
        if not query_parts:
            row = self._get_conn().execute(
                "SELECT name FROM series WHERE id = ?",
                (self.series_id,)
            ).fetchone()
            series_name = row["name"] if row else "series"
            query_parts.append(f"chapter {chapter_num} {series_name}")
        
        query = " ".join(query_parts)
        
        # Truncate to reasonable length for embedding model
        if len(query) > 500:
            query = query[:500]
        
        log.info(f"Built RAG query from panels: {len(query)} chars, "
                 f"{len(query_parts)} components")
        
        return query
    
    # ============================================================
    # 3. Load RAG Context from Vector Search
    # ============================================================
    
    def _load_rag_context(self, conn: sqlite3.Connection, 
                          query: str) -> str:
        """
        Load RAG context using vector similarity search.
        
        Searches embeddings table for:
        - Similar characters (by name/alias/context)
        - Related plot threads
        - Similar scenes from prior chapters
        
        Returns:
            Formatted context string
        """
        if not query or len(query) < 10:
            return ""
        
        # Try to get embeddings and search
        try:
            import numpy as np
            from sentence_transformers import SentenceTransformer
            
            # Load model (cached in memory)
            if not hasattr(self, '_model'):
                self._model = SentenceTransformer('all-MiniLM-L6-v2')
            
            # Encode query
            query_embedding = self._model.encode(query)
            
            # Search embeddings table
            rows = conn.execute("""
                SELECT entity_type, entity_id, text_content, embedding
                FROM embeddings 
                WHERE series_id = ?
            """, (self.series_id,)).fetchall()
            
            if not rows:
                log.info("No embeddings found for RAG search")
                return ""
            
            # Compute cosine similarity
            results = []
            for row in rows:
                emb_blob = row['embedding']
                if emb_blob:
                    emb = np.frombuffer(emb_blob, dtype=np.float32)
                    sim = float(np.dot(query_embedding, emb) / 
                               (np.linalg.norm(query_embedding) * np.linalg.norm(emb) + 1e-8))
                    results.append({
                        "type": row['entity_type'],
                        "id": row['entity_id'],
                        "text": row['text_content'],
                        "similarity": sim
                    })
            
            # Sort by similarity, take top 5
            results.sort(key=lambda x: x['similarity'], reverse=True)
            top_results = results[:5]
            
            if not top_results:
                return ""
            
            # Format context
            parts = ["--- RAG CONTEXT (semantic search) ---"]
            for r in top_results:
                parts.append(f"[{r['type']}] {r['text'][:200]}")
            
            return "\n".join(parts)
        
        except ImportError:
            log.warning("numpy/sentence-transformers not available for RAG")
            return ""
        except Exception as e:
            log.warning(f"RAG search failed: {e}")
            return ""
    
    # ============================================================
    # 4. Token Budget Enforcement
    # ============================================================
    
    def _enforce_token_budget(self, compact_memory: str, 
                               rag_context: str) -> Tuple[str, bool]:
        """
        Combine contexts and enforce token budget.
        
        Strategy:
        1. Compact memory is always included (high value)
        2. RAG context fills remaining budget
        3. If over budget, trim RAG first, then compact memory
        
        Returns:
            (combined_text, truncated_bool)
        """
        compact_tokens = _estimate_tokens(compact_memory)
        rag_tokens = _estimate_tokens(rag_context)
        total_tokens = compact_tokens + rag_tokens
        
        if total_tokens <= self.token_budget:
            return compact_memory + "\n\n" + rag_context, False
        
        # Need to truncate
        remaining_budget = self.token_budget - compact_tokens
        
        if remaining_budget > 50 and rag_tokens > 0:
            # Trim RAG context
            max_rag_chars = remaining_budget * 4
            if len(rag_context) > max_rag_chars:
                rag_context = rag_context[:max_rag_chars] + "\n...[truncated]"
            return compact_memory + "\n\n" + rag_context, True
        
        # RAG didn't fit, compact memory only
        if compact_tokens > self.token_budget:
            # Trim compact memory (keep first 80% of budget)
            max_compact_chars = int(self.token_budget * 0.8) * 4
            compact_memory = compact_memory[:max_compact_chars] + "\n...[truncated]"
        
        return compact_memory, True


# ============================================================
# Convenience function for quick context loading
# ============================================================

def load_context_for_chapter(db_path: str, series_id: int,
                              chapter_num: int,
                              panel_ocr_data: Optional[Dict] = None,
                              analysis: Optional[Dict] = None,
                              token_budget: int = 1200,
                              series_name: str = None) -> Dict:
    """
    Convenience function to load context for a chapter.
    
    Usage:
        context = load_context_for_chapter(
            db_path="workspace/projects/InfiniteMage/pipeline.db",
            series_id=1,
            chapter_num=2,
            panel_ocr_data=ocr_data,
            analysis=analysis_data,
            series_name="InfiniteMage"
        )
        print(context["combined"])  # Ready-to-use context string
    """
    loader = ContextLoader(db_path, series_id, token_budget, series_name)
    try:
        return loader.load_context_for_chapter(
            chapter_num, panel_ocr_data, analysis
        )
    finally:
        loader.close()


# ============================================================
# CLI test
# ============================================================

if __name__ == "__main__":
    import sys
    
    db_path = r"C:\Users\pravi\manhwa_recap\workspace\projects\ComicsInfiniteMage059befe1\pipeline.db"
    
    # Find series_id
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT id FROM series WHERE name LIKE '%Infinite%'"
    ).fetchone()
    conn.close()
    
    if not row:
        print("No series found in database")
        sys.exit(1)
    
    series_id = row["id"]
    
    # Test with mock panel data
    mock_panels = {
        "1": {
            "characters_visible": ["Kai", "Bjorn"],
            "dialogue": "You think you can defeat me?",
            "visual_description": "Two fighters in an arena, one attacking with a sword"
        },
        "2": {
            "characters_visible": ["Kai"],
            "dialogue": "I will not give up!",
            "visual_description": "Kai defending against an attack, magic glowing around him"
        }
    }
    
    print("=== Testing ContextLoader ===")
    loader = ContextLoader(db_path, series_id, token_budget=1200)
    
    context = loader.load_context_for_chapter(
        chapter_num=2,
        panel_ocr_data=mock_panels
    )
    
    print(f"\n--- Compact Memory ({_estimate_tokens(context['compact_memory'])} tokens) ---")
    print(context["compact_memory"][:500])
    
    print(f"\n--- RAG Query ---")
    print(context["rag_query"])
    
    print(f"\n--- RAG Context ({_estimate_tokens(context['rag_context'])} tokens) ---")
    print(context["rag_context"][:300] if context["rag_context"] else "(empty)")
    
    print(f"\n--- Summary ---")
    print(f"Total tokens: {context['total_tokens']}")
    print(f"Truncated: {context['truncated']}")
    
    loader.close()
