"""Test embedding storage and retrieval"""
import sys, os, tempfile, sqlite3
sys.path.insert(0, r"C:\Users\pravi\manhwa_recap")

from agents.database import init_schema, store_embedding, search_embeddings, get_db_path


def test_store_and_search_embeddings():
    """Test storing and searching embeddings."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row
        
        # Create series
        conn.execute("INSERT INTO series (name) VALUES ('Test Manga')")
        conn.commit()
        series_id = conn.execute("SELECT id FROM series WHERE name = 'Test Manga'").fetchone()["id"]
        
        # Create mock embeddings (384-dim like all-MiniLM-L6-v2)
        import numpy as np
        
        # Character 1: Kai
        emb1 = np.random.randn(384).astype(np.float32)
        emb1 = emb1 / np.linalg.norm(emb1)  # Normalize
        
        # Character 2: Luna
        emb2 = np.random.randn(384).astype(np.float32)
        emb2 = emb2 / np.linalg.norm(emb2)
        
        # Store embeddings
        id1 = store_embedding(conn, series_id, "character", "Kai", emb1, "Character: Kai | Role: protagonist")
        id2 = store_embedding(conn, series_id, "character", "Luna", emb2, "Character: Luna | Role: heroine")
        
        assert id1 > 0
        assert id2 > 0
        
        # Search for similar to emb1
        results = search_embeddings(conn, series_id, emb1, "character", top_k=2)
        
        assert len(results) == 2
        assert results[0]["entity_id"] == "Kai"  # Should be most similar
        assert results[0]["similarity"] > 0.99  # Same vector = similarity ~1
        
        print("PASS: store and search embeddings")
    
    finally:
        conn.close()
        os.unlink(db_path)


def test_get_db_path():
    """Test get_db_path function."""
    # Default path
    path1 = get_db_path()
    assert "manhwa_recap.db" in path1
    
    # Series-specific path
    path2 = get_db_path("Test Manga")
    assert "pipeline.db" in path2
    assert "TestManga" in path2
    
    print("PASS: get_db_path")


def test_search_with_entity_type_filter():
    """Test filtering search by entity type."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        init_schema(db_path)
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row
        
        conn.execute("INSERT INTO series (name) VALUES ('Test Manga')")
        conn.commit()
        series_id = conn.execute("SELECT id FROM series WHERE name = 'Test Manga'").fetchone()["id"]
        
        import numpy as np
        
        emb = np.random.randn(384).astype(np.float32)
        emb = emb / np.linalg.norm(emb)
        
        # Store as character and plot_thread
        store_embedding(conn, series_id, "character", "Kai", emb, "Kai character")
        store_embedding(conn, series_id, "plot_thread", "Mystery", emb, "Mystery plot")
        
        # Search only characters
        char_results = search_embeddings(conn, series_id, emb, "character", top_k=10)
        assert len(char_results) == 1
        assert char_results[0]["entity_type"] == "character"
        
        # Search only plot threads
        plot_results = search_embeddings(conn, series_id, emb, "plot_thread", top_k=10)
        assert len(plot_results) == 1
        assert plot_results[0]["entity_type"] == "plot_thread"
        
        # Search all
        all_results = search_embeddings(conn, series_id, emb, None, top_k=10)
        assert len(all_results) == 2
        
        print("PASS: search with entity type filter")
    
    finally:
        conn.close()
        os.unlink(db_path)


if __name__ == "__main__":
    print("=== Embedding Storage Tests ===\n")
    test_get_db_path()
    test_store_and_search_embeddings()
    test_search_with_entity_type_filter()
    print("\n=== All tests passed! ===")
