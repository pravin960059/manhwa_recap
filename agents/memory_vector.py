"""
Vector-based memory layer for efficient semantic search over character/plot memory.
Uses sentence-transformers for embeddings and FAISS for fast similarity search.
"""
import json
import os
import pickle
import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any

import numpy as np

# Try to import FAISS and sentence-transformers
try:
    import faiss
    FAISS_AVAILABLE = True
except ImportError:
    FAISS_AVAILABLE = False
    faiss = None

try:
    from sentence_transformers import SentenceTransformer
    SENTENCE_TRANSFORMERS_AVAILABLE = True
except ImportError:
    SENTENCE_TRANSFORMERS_AVAILABLE = False
    SentenceTransformer = None

from agents.common import load_config, get_logger
from agents.database import get_db_path, store_embedding, search_embeddings

log = get_logger("memory_vector")

# Default embedding model - small, fast, good quality
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIM = 384  # Dimension for all-MiniLM-L6-v2


class VectorMemory:
    """
    Vector-based memory for semantic search over manhwa recap data.
    Maintains FAISS indices for characters, plot points, and relationships.
    """
    
    def __init__(self, series_name: str, embedding_model: str = DEFAULT_EMBEDDING_MODEL,
                 db_path: str = None):
        self.series_name = series_name
        self.embedding_model_name = embedding_model
        self.model = None
        self._init_model()
        
        # Storage paths
        safe_name = re.sub(r'[<>:"/\\|?*]', '_', str(series_name)).strip()
        self.base_dir = os.path.join("workspace", "projects", safe_name, "vector_memory")
        os.makedirs(self.base_dir, exist_ok=True)
        
        # SQLite database path
        self.db_path = db_path or get_db_path(series_name)
        
        # FAISS indices
        self.char_index = None
        self.plot_index = None
        self.relationship_index = None
        
        # Metadata mappings (index -> original data)
        self.char_metadata = []
        self.plot_metadata = []
        self.relationship_metadata = []
        
        # Load existing indices if available
        self._load_indices()
    
    def _init_model(self):
        """Initialize the sentence transformer model."""
        if not SENTENCE_TRANSFORMERS_AVAILABLE:
            log.warning("sentence-transformers not available. Vector memory disabled.")
            return
        if not FAISS_AVAILABLE:
            log.warning("FAISS not available. Vector memory disabled.")
            return
        
        try:
            self.model = SentenceTransformer(self.embedding_model_name)
            log.info(f"Loaded embedding model: {self.embedding_model_name}")
        except Exception as e:
            log.error(f"Failed to load embedding model: {e}")
            self.model = None
    
    def _get_index_path(self, index_type: str) -> str:
        return os.path.join(self.base_dir, f"{index_type}_index.faiss")
    
    def _get_metadata_path(self, index_type: str) -> str:
        return os.path.join(self.base_dir, f"{index_type}_metadata.pkl")
    
    def _load_indices(self):
        """Load FAISS indices and metadata from disk."""
        if not FAISS_AVAILABLE or self.model is None:
            return
        
        for index_type in ["char", "plot", "relationship"]:
            index_path = self._get_index_path(index_type)
            meta_path = self._get_metadata_path(index_type)
            
            if os.path.exists(index_path) and os.path.exists(meta_path):
                try:
                    index = faiss.read_index(index_path)
                    with open(meta_path, "rb") as f:
                        metadata = pickle.load(f)
                    
                    if index_type == "char":
                        self.char_index = index
                        self.char_metadata = metadata
                    elif index_type == "plot":
                        self.plot_index = index
                        self.plot_metadata = metadata
                    elif index_type == "relationship":
                        self.relationship_index = index
                        self.relationship_metadata = metadata
                    
                    log.info(f"Loaded {index_type} index with {len(metadata)} entries")
                except Exception as e:
                    log.warning(f"Failed to load {index_type} index: {e}")
    
    def _save_index(self, index_type: str):
        """Save FAISS index and metadata to disk."""
        if not FAISS_AVAILABLE:
            return
        
        index_map = {
            "char": (self.char_index, self.char_metadata),
            "plot": (self.plot_index, self.plot_metadata),
            "relationship": (self.relationship_index, self.relationship_metadata),
        }
        
        index, metadata = index_map.get(index_type, (None, None))
        if index is None:
            return
        
        try:
            faiss.write_index(index, self._get_index_path(index_type))
            with open(self._get_metadata_path(index_type), "wb") as f:
                pickle.dump(metadata, f)
            log.debug(f"Saved {index_type} index with {len(metadata)} entries")
        except Exception as e:
            log.error(f"Failed to save {index_type} index: {e}")
    
    def _create_index(self, dimension: int = EMBEDDING_DIM):
        """Create a new FAISS index (using IndexFlatIP for cosine similarity)."""
        if not FAISS_AVAILABLE:
            return None
        # IndexFlatIP with normalized vectors = cosine similarity
        index = faiss.IndexFlatIP(dimension)
        return index
    
    def _encode(self, texts: List[str]) -> np.ndarray:
        """Encode texts to normalized embeddings with LRU caching for fast retrieval."""
        if self.model is None or not texts:
            return np.array([])
        
        # Check cache for single text encoding
        cached_vecs = []
        uncached_texts = []
        uncached_indices = []

        for idx, text in enumerate(texts):
            if hasattr(self, "_embed_cache") and text in self._embed_cache:
                cached_vecs.append((idx, self._embed_cache[text]))
            else:
                uncached_texts.append(text)
                uncached_indices.append(idx)

        if uncached_texts:
            new_embeddings = self.model.encode(uncached_texts, normalize_embeddings=True, show_progress_bar=False)
            if not hasattr(self, "_embed_cache"):
                self._embed_cache = {}
            for text, vec in zip(uncached_texts, new_embeddings):
                self._embed_cache[text] = vec

            all_vecs = [None] * len(texts)
            for idx, vec in cached_vecs:
                all_vecs[idx] = vec
            for idx, vec in zip(uncached_indices, new_embeddings):
                all_vecs[idx] = vec
            return np.array(all_vecs, dtype=np.float32)

        return np.array([vec for _, vec in sorted(cached_vecs)], dtype=np.float32)
    
    def _store_embeddings_to_sqlite(self, entity_type: str, metadata: List[Dict],
                                     embeddings: np.ndarray, texts: List[str]):
        """Store embeddings to SQLite database."""
        import sqlite3
        
        if not os.path.exists(self.db_path):
            return
        
        try:
            conn = sqlite3.connect(self.db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            conn.row_factory = sqlite3.Row
            
            # Get series_id
            series_row = conn.execute(
                "SELECT id FROM series WHERE name = ?",
                (self.series_name,)
            ).fetchone()
            
            if not series_row:
                conn.close()
                return
            
            series_id = series_row["id"]
            stored_count = 0
            
            for i, meta in enumerate(metadata):
                entity_id = meta.get("name", meta.get("thread_id", str(i)))
                text = texts[i] if i < len(texts) else ""
                embedding = embeddings[i] if i < len(embeddings) else None
                
                if embedding is not None:
                    store_embedding(conn, series_id, entity_type, entity_id, embedding, text)
                    stored_count += 1
            
            conn.close()
            log.debug(f"Stored {stored_count} embeddings to SQLite for {entity_type}")
        except Exception as e:
            log.warning(f"Failed to store embeddings to SQLite: {e}")
    
    def _search_sqlite(self, entity_type: str, query: str, top_k: int = 5) -> List[Dict]:
        """Search embeddings in SQLite using cosine similarity."""
        import sqlite3
        
        if not os.path.exists(self.db_path):
            return []
        
        try:
            conn = sqlite3.connect(self.db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            conn.row_factory = sqlite3.Row
            
            # Get series_id
            series_row = conn.execute(
                "SELECT id FROM series WHERE name = ?",
                (self.series_name,)
            ).fetchone()
            
            if not series_row:
                conn.close()
                return []
            
            series_id = series_row["id"]
            
            # Encode query
            query_emb = self._encode([query])
            if len(query_emb) == 0:
                conn.close()
                return []
            
            # Use database.py search_embeddings
            results = search_embeddings(conn, series_id, query_emb[0], entity_type, top_k)
            
            conn.close()
            return results
        except Exception as e:
            log.warning(f"SQLite search failed: {e}")
            return []
    
    def _add_to_index(self, index, embeddings: np.ndarray):
        """Add embeddings to FAISS index."""
        if index is None or len(embeddings) == 0:
            return
        index.add(embeddings)
    
    # ==================== CHARACTER INDEXING ====================
    
    def index_characters(self, character_catalog: Dict, character_graph: Dict):
        """Index characters for semantic search."""
        if not FAISS_AVAILABLE or self.model is None:
            return
        
        texts = []
        metadata = []
        
        for name, info in character_catalog.items():
            # Create rich text representation for embedding
            parts = [f"Character: {name}"]
            
            if info.get("description"):
                parts.append(f"Description: {info['description']}")
            
            if info.get("role"):
                parts.append(f"Role: {info['role']}")
            
            if info.get("gender") and info["gender"] != "unknown":
                parts.append(f"Gender: {info['gender']}")
            
            # Add relationships
            relationships = info.get("relationships", {})
            if relationships:
                rel_text = ", ".join([f"{k}: {v}" for k, v in relationships.items()])
                parts.append(f"Relationships: {rel_text}")
            
            # Add graph relationships
            graph_nodes = character_graph.get("nodes", {})
            if name in graph_nodes:
                node = graph_nodes[name]
                if node.get("aliases"):
                    parts.append(f"Aliases: {', '.join(node['aliases'])}")
            
            graph_edges = character_graph.get("edges", [])
            char_edges = [e for e in graph_edges if e.get("source") == name or e.get("target") == name]
            if char_edges:
                edge_texts = []
                for e in char_edges:
                    other = e["target"] if e["source"] == name else e["source"]
                    edge_texts.append(f"{e['type']}({e.get('strength', 5)}) with {other}")
                parts.append(f"Connections: {'; '.join(edge_texts)}")
            
            text = " | ".join(parts)
            texts.append(text)
            metadata.append({
                "name": name,
                "first_chapter": info.get("first_appeared_chapter"),
                "last_chapter": info.get("last_chapter_visible"),
                "appearances": info.get("appearances", 0),
                "role": info.get("role"),
            })
        
        if texts:
            embeddings = self._encode(texts)
            if len(embeddings) > 0:
                if self.char_index is None:
                    self.char_index = self._create_index(embeddings.shape[1])
                self._add_to_index(self.char_index, embeddings)
                self.char_metadata = metadata
                self._save_index("char")
                
                # Dual-write to SQLite
                self._store_embeddings_to_sqlite("character", metadata, embeddings, texts)
                
                log.info(f"Indexed {len(texts)} characters")
    
    def search_characters(self, query: str, top_k: int = 5) -> List[Dict]:
        """Search for characters semantically similar to query."""
        if not FAISS_AVAILABLE or self.char_index is None or self.model is None:
            # Fallback to SQLite search
            return self._search_sqlite("character", query, top_k)
        
        query_emb = self._encode([query])
        if len(query_emb) == 0:
            return []
        
        scores, indices = self.char_index.search(query_emb, min(top_k, len(self.char_metadata)))
        
        results = []
        for score, idx in zip(scores[0], indices[0]):
            if idx >= 0 and idx < len(self.char_metadata):
                meta = self.char_metadata[idx].copy()
                meta["similarity_score"] = float(score)
                results.append(meta)
        
        return results
    
    # ==================== PLOT INDEXING ====================
    
    def index_plot_threads(self, plot_threads: List[Dict], chapter_endings: Dict):
        """Index plot threads and chapter endings for semantic search."""
        if not FAISS_AVAILABLE or self.model is None:
            return
        
        texts = []
        metadata = []
        
        # Index plot threads
        for thread in plot_threads:
            if thread.get("status") in ["active", "unresolved"]:
                parts = [f"Plot Thread: {thread.get('description', '')}"]
                if thread.get("type"):
                    parts.append(f"Type: {thread['type']}")
                if thread.get("characters"):
                    parts.append(f"Characters: {', '.join(thread['characters'])}")
                
                text = " | ".join(parts)
                texts.append(text)
                metadata.append({
                    "type": "plot_thread",
                    "thread_id": thread.get("thread_id"),
                    "description": thread.get("description"),
                    "status": thread.get("status"),
                    "introduced_chapter": thread.get("introduced_chapter"),
                })
        
        # Index chapter endings
        for ch_num, ending in chapter_endings.items():
            text = f"Chapter {ch_num} ending: {ending}"
            texts.append(text)
            metadata.append({
                "type": "chapter_ending",
                "chapter": int(ch_num),
                "content": ending,
            })
        
        if texts:
            embeddings = self._encode(texts)
            if len(embeddings) > 0:
                if self.plot_index is None:
                    self.plot_index = self._create_index(embeddings.shape[1])
                self._add_to_index(self.plot_index, embeddings)
                self.plot_metadata = metadata
                self._save_index("plot")
                
                # Dual-write to SQLite
                self._store_embeddings_to_sqlite("plot_thread", metadata, embeddings, texts)
                
                log.info(f"Indexed {len(texts)} plot threads/endings")
    
    def search_plot(self, query: str, top_k: int = 5) -> List[Dict]:
        """Search for relevant plot points."""
        if not FAISS_AVAILABLE or self.plot_index is None or self.model is None:
            # Fallback to SQLite search
            return self._search_sqlite("plot_thread", query, top_k)
        
        query_emb = self._encode([query])
        if len(query_emb) == 0:
            return []
        
        scores, indices = self.plot_index.search(query_emb, min(top_k, len(self.plot_metadata)))
        
        results = []
        for score, idx in zip(scores[0], indices[0]):
            if idx >= 0 and idx < len(self.plot_metadata):
                meta = self.plot_metadata[idx].copy()
                meta["similarity_score"] = float(score)
                results.append(meta)
        
        return results
    
    # ==================== RELATIONSHIP INDEXING ====================
    
    def index_relationships(self, character_graph: Dict):
        """Index character relationships for semantic search."""
        if not FAISS_AVAILABLE or self.model is None:
            return
        
        texts = []
        metadata = []
        
        edges = character_graph.get("edges", [])
        for edge in edges:
            source = edge.get("source", "")
            target = edge.get("target", "")
            rel_type = edge.get("type", "unknown")
            strength = edge.get("strength", 5)
            history = edge.get("history", [])
            
            # Create text representation
            parts = [f"Relationship: {source} --{rel_type}(str:{strength})--> {target}"]
            
            if history:
                hist_text = "; ".join([f"Ch{h['chapter']}: {h.get('change', h['type'])}" for h in history[-3:]])
                parts.append(f"History: {hist_text}")
            
            text = " | ".join(parts)
            texts.append(text)
            metadata.append({
                "source": source,
                "target": target,
                "type": rel_type,
                "strength": strength,
                "first_seen": edge.get("first_seen"),
                "last_seen": edge.get("last_seen"),
            })
        
        if texts:
            embeddings = self._encode(texts)
            if len(embeddings) > 0:
                if self.relationship_index is None:
                    self.relationship_index = self._create_index(embeddings.shape[1])
                self._add_to_index(self.relationship_index, embeddings)
                self.relationship_metadata = metadata
                self._save_index("relationship")
                
                # Dual-write to SQLite
                self._store_embeddings_to_sqlite("relationship", metadata, embeddings, texts)
                
                log.info(f"Indexed {len(texts)} relationships")
    
    def search_relationships(self, query: str, top_k: int = 5) -> List[Dict]:
        """Search for relevant relationships."""
        if not FAISS_AVAILABLE or self.relationship_index is None or self.model is None:
            # Fallback to SQLite search
            return self._search_sqlite("relationship", query, top_k)
        
        query_emb = self._encode([query])
        if len(query_emb) == 0:
            return []
        
        scores, indices = self.relationship_index.search(query_emb, min(top_k, len(self.relationship_metadata)))
        
        results = []
        for score, idx in zip(scores[0], indices[0]):
            if idx >= 0 and idx < len(self.relationship_metadata):
                meta = self.relationship_metadata[idx].copy()
                meta["similarity_score"] = float(score)
                results.append(meta)
        
        return results
    
    # ==================== CONTEXT BUILDING ====================
    
    def build_context_for_chapter(self, query: str, max_chars: int = 2000) -> str:
        """
        Build a compact, semantically relevant context for script generation.
        Returns formatted text with relevant characters, plot points, and relationships.
        """
        if not FAISS_AVAILABLE or self.model is None:
            return ""
        
        context_parts = []
        
        # Search for relevant characters
        char_results = self.search_characters(query, top_k=10)
        if char_results:
            context_parts.append("[RELEVANT CHARACTERS]")
            for c in char_results:
                line = f"{c['name']} [role:{c.get('role','?')}, ch{c.get('first_chapter','?')}-{c.get('last_chapter','?')}, {c.get('appearances',0)} apps] (score: {c.get('similarity_score',0):.2f})"
                context_parts.append(line)
        
        # Search for relevant plot points
        plot_results = self.search_plot(query, top_k=5)
        if plot_results:
            context_parts.append("\n[RELEVANT PLOT POINTS]")
            for p in plot_results:
                if p.get("type") == "plot_thread":
                    line = f"Thread: {p.get('description','')} (ch{p.get('introduced_chapter','?')})"
                else:
                    line = f"Ch{p.get('chapter','?')} ending: {p.get('content','')[:80]}"
                context_parts.append(line)
        
        # Search for relevant relationships
        rel_results = self.search_relationships(query, top_k=5)
        if rel_results:
            context_parts.append("\n[RELEVANT RELATIONSHIPS]")
            for r in rel_results:
                line = f"{r['source']} --{r['type']}(str:{r['strength']})--> {r['target']} (ch{r.get('first_seen','?')}-{r.get('last_seen','?')})"
                context_parts.append(line)
        
        result = "\n".join(context_parts)
        if len(result) > max_chars:
            result = result[:max_chars].rsplit("\n", 1)[0] + "\n... (truncated)"
        
        return result
    
    def get_stats(self) -> Dict:
        """Get statistics about the vector memory."""
        return {
            "available": FAISS_AVAILABLE and SENTENCE_TRANSFORMERS_AVAILABLE and self.model is not None,
            "embedding_model": self.embedding_model_name,
            "characters_indexed": len(self.char_metadata),
            "plot_points_indexed": len(self.plot_metadata),
            "relationships_indexed": len(self.relationship_metadata),
        }


# Global instance cache
_vector_memory_cache = {}


def get_vector_memory(series_name: str) -> VectorMemory:
    """Get or create vector memory instance for a series."""
    if series_name not in _vector_memory_cache:
        _vector_memory_cache[series_name] = VectorMemory(series_name)
    return _vector_memory_cache[series_name]


def update_vector_memory_from_json(series_name: str):
    """Update vector memory from existing JSON memory file."""
    from agents.memory import load_memory
    
    mem = load_memory(series_name)
    vm = get_vector_memory(series_name)
    
    # Index all components
    catalog = mem.get("character_catalog", {})
    graph = mem.get("character_graph", {})
    plot_threads = mem.get("plot_threads", [])
    chapter_endings = mem.get("chapter_endings", {})
    
    vm.index_characters(catalog, graph)
    vm.index_plot_threads(plot_threads, chapter_endings)
    vm.index_relationships(graph)
    
    log.info(f"Vector memory updated for {series_name}: {vm.get_stats()}")
    return vm


def update_vector_memory_incremental(series_name: str, chapter_num: int, chapter_data: Dict):
    """
    Incrementally update vector memory with new chapter data.
    More efficient than full rebuild - only adds new embeddings.
    """
    from agents.memory import load_memory
    
    vm = get_vector_memory(series_name)
    
    # Load current memory to get full graph for relationship indexing
    mem = load_memory(series_name)
    graph = mem.get("character_graph", {})
    
    # Index new characters
    new_chars = chapter_data.get("character_catalog", {})
    if new_chars:
        vm.index_characters(new_chars, graph)
    
    # Index new plot threads
    plot_threads = chapter_data.get("plot_threads", [])
    if plot_threads:
        # Get chapter endings including the new one
        endings = {str(chapter_num): chapter_data.get("chapter_ending", "")}
        vm.index_plot_threads(plot_threads, endings)
    
    # Index new relationships
    new_appearances = chapter_data.get("character_appearances", {})
    if new_appearances or graph.get("edges"):
        vm.index_relationships(graph)
    
    log.info(f"Vector memory incrementally updated for {series_name} chapter {chapter_num}: {vm.get_stats()}")
    return vm


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Vector Memory Management")
    parser.add_argument("--series", required=True, help="Series name")
    parser.add_argument("--rebuild", action="store_true", help="Rebuild from JSON memory")
    parser.add_argument("--stats", action="store_true", help="Show stats")
    parser.add_argument("--search", help="Search query")
    parser.add_argument("--top-k", type=int, default=5, help="Top K results")
    args = parser.parse_args()
    
    vm = get_vector_memory(args.series)
    
    if args.rebuild:
        update_vector_memory_from_json(args.series)
    
    if args.stats:
        print(json.dumps(vm.get_stats(), indent=2))
    
    if args.search:
        print(f"\n=== Character Search: {args.search} ===")
        for r in vm.search_characters(args.search, args.top_k):
            print(f"  {r['name']} (score: {r['similarity_score']:.3f})")
        
        print(f"\n=== Plot Search: {args.search} ===")
        for r in vm.search_plot(args.search, args.top_k):
            print(f"  {r}")
        
        print(f"\n=== Relationship Search: {args.search} ===")
        for r in vm.search_relationships(args.search, args.top_k):
            print(f"  {r['source']} --{r['type']}--> {r['target']} (score: {r['similarity_score']:.3f})")
        
        print(f"\n=== Context for Chapter ===")
        context = vm.build_context_for_chapter(args.search)
        print(context)