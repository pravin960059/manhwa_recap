"""
Prompt Cache for LLM responses.
Caches static system prompt + dynamic user prompt combinations.
Uses content-addressable storage with SHA256 keys.
"""
import os
import json
import hashlib
import logging
import time
from typing import Optional, Dict, Any, List
from pathlib import Path

from agents.common import load_config, get_logger, get_project_dir

log = get_logger("prompt_cache")


class PromptCache:
    """
    Content-addressable prompt cache.
    
    Cache key = SHA256(system_prompt + "|" + user_prompt + "|" + model_name)
    
    Stores: response content, metadata (tokens, latency, timestamp)
    """
    
    def __init__(self, series_name: str, config: Optional[Dict] = None):
        if config is None:
            config = load_config()
        
        cache_config = config.get("prompt_cache", {})
        self.enabled = cache_config.get("enabled", True)
        self.max_entries = cache_config.get("max_entries", 10000)
        self.ttl_days = cache_config.get("ttl_days", 30)
        
        # Resolve cache directory with series name
        cache_dir_template = cache_config.get("cache_dir", "workspace/projects/{series}/prompt_cache")
        self.cache_dir = Path(cache_dir_template.format(series=series_name))
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        
        self.index_file = self.cache_dir / "index.json"
        self._index = self._load_index()
        
        log.info(f"Prompt cache initialized: {self.cache_dir} ({len(self._index)} entries)")
    
    def _load_index(self) -> Dict:
        """Load cache index from disk."""
        if self.index_file.exists():
            try:
                with open(self.index_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                log.warning(f"Failed to load prompt cache index: {e}")
        return {}
    
    def _save_index(self):
        """Save cache index to disk."""
        try:
            with open(self.index_file, "w", encoding="utf-8") as f:
                json.dump(self._index, f, indent=2)
        except Exception as e:
            log.warning(f"Failed to save prompt cache index: {e}")
    
    def _make_key(self, system_prompt: str, user_prompt: str, model: str = "auto") -> str:
        """Generate cache key from prompts and model."""
        content = f"{system_prompt}|{user_prompt}|{model}"
        return hashlib.sha256(content.encode()).hexdigest()[:32]
    
    def _is_expired(self, entry: Dict) -> bool:
        """Check if cache entry has expired."""
        if self.ttl_days <= 0:
            return False
        age_days = (time.time() - entry.get("timestamp", 0)) / 86400
        return age_days > self.ttl_days
    
    def _evict_if_needed(self):
        """Evict old entries if over max_entries."""
        if len(self._index) >= self.max_entries:
            # Sort by timestamp, remove oldest
            sorted_entries = sorted(
                self._index.items(),
                key=lambda x: x[1].get("timestamp", 0)
            )
            # Remove 20% oldest
            remove_count = max(1, int(self.max_entries * 0.2))
            for key, _ in sorted_entries[:remove_count]:
                # Delete response file
                resp_file = self.cache_dir / f"{key}.json"
                if resp_file.exists():
                    resp_file.unlink()
                del self._index[key]
            log.info(f"Evicted {remove_count} old prompt cache entries")
    
    def get(self, system_prompt: str, user_prompt: str, model: str = "auto") -> Optional[str]:
        """
        Get cached response if available.
        
        Returns:
            Cached response content, or None if not found/expired
        """
        if not self.enabled:
            return None
        
        key = self._make_key(system_prompt, user_prompt, model)
        
        if key not in self._index:
            return None
        
        entry = self._index[key]
        
        if self._is_expired(entry):
            log.debug(f"Cache entry expired: {key[:8]}")
            self._remove_entry(key)
            return None
        
        # Load response
        resp_file = self.cache_dir / f"{key}.json"
        if not resp_file.exists():
            log.warning(f"Cache response file missing: {key[:8]}")
            self._remove_entry(key)
            return None
        
        try:
            with open(resp_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            
            # Update hit count and last access
            entry["hit_count"] = entry.get("hit_count", 0) + 1
            entry["last_access"] = time.time()
            self._save_index()
            
            log.info(f"Prompt cache HIT: {key[:8]} (hits: {entry['hit_count']})")
            return data.get("response")
            
        except Exception as e:
            log.warning(f"Failed to load cached response: {e}")
            self._remove_entry(key)
            return None
    
    def set(self, system_prompt: str, user_prompt: str, response: str, model: str = "auto", metadata: Optional[Dict] = None):
        """Store response in cache."""
        if not self.enabled:
            return
        
        key = self._make_key(system_prompt, user_prompt, model)
        
        # Evict if needed
        self._evict_if_needed()
        
        # Store response
        resp_file = self.cache_dir / f"{key}.json"
        try:
            data = {
                "response": response,
                "model": model,
                "metadata": metadata or {},
                "cached_at": time.time(),
            }
            with open(resp_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception as e:
            log.warning(f"Failed to write cache response: {e}")
            return
        
        # Update index
        self._index[key] = {
            "timestamp": time.time(),
            "model": model,
            "system_prompt_hash": hashlib.sha256(system_prompt.encode()).hexdigest()[:16],
            "user_prompt_hash": hashlib.sha256(user_prompt.encode()).hexdigest()[:16],
            "hit_count": 0,
            "metadata": metadata or {},
        }
        self._save_index()
        
        log.debug(f"Prompt cache SET: {key[:8]}")
    
    def _remove_entry(self, key: str):
        """Remove entry from cache."""
        resp_file = self.cache_dir / f"{key}.json"
        if resp_file.exists():
            resp_file.unlink()
        if key in self._index:
            del self._index[key]
            self._save_index()
    
    def invalidate(self, pattern: Optional[str] = None):
        """Invalidate entries matching pattern in user prompt hash."""
        if pattern is None:
            # Clear all
            for key in list(self._index.keys()):
                self._remove_entry(key)
            log.info("Prompt cache fully invalidated")
        else:
            # Match by user prompt hash prefix
            removed = 0
            for key, entry in list(self._index.items()):
                if entry.get("user_prompt_hash", "").startswith(pattern):
                    self._remove_entry(key)
                    removed += 1
            log.info(f"Prompt cache invalidated {removed} entries matching '{pattern}'")
    
    def get_stats(self) -> Dict:
        """Get cache statistics."""
        total_hits = sum(e.get("hit_count", 0) for e in self._index.values())
        return {
            "entries": len(self._index),
            "total_hits": total_hits,
            "cache_dir": str(self.cache_dir),
            "enabled": self.enabled,
        }
    
    def cleanup_expired(self) -> int:
        """Remove all expired entries. Returns count removed."""
        removed = 0
        for key, entry in list(self._index.items()):
            if self._is_expired(entry):
                self._remove_entry(key)
                removed += 1
        if removed:
            log.info(f"Cleaned up {removed} expired prompt cache entries")
        return removed


# Global cache instances per series
_cache_instances: Dict[str, PromptCache] = {}


def get_prompt_cache(series_name: str, config: Optional[Dict] = None) -> PromptCache:
    """Get or create prompt cache for series."""
    if series_name not in _cache_instances:
        _cache_instances[series_name] = PromptCache(series_name, config)
    return _cache_instances[series_name]


def invalidate_series_cache(series_name: str):
    """Invalidate all caches for a series."""
    if series_name in _cache_instances:
        _cache_instances[series_name].invalidate()


if __name__ == "__main__":
    # Test
    cache = PromptCache("test_series")
    
    sys_prompt = "You are a helpful assistant."
    user_prompt = "Hello, world!"
    
    # Miss
    result = cache.get(sys_prompt, user_prompt)
    print(f"First get (should be None): {result}")
    
    # Set
    cache.set(sys_prompt, user_prompt, "Hello! How can I help you?", "test-model")
    
    # Hit
    result = cache.get(sys_prompt, user_prompt)
    print(f"Second get (should hit): {result}")
    
    # Stats
    print(f"Stats: {cache.get_stats()}")