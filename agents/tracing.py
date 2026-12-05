import os
import time
import hashlib
import logging
from functools import wraps
from typing import Optional, Dict, Any

try:
    from langfuse import Langfuse
    LANGFUSE_AVAILABLE = True
except ImportError:
    LANGFUSE_AVAILABLE = False

from agents.common import load_config

log = logging.getLogger("manhwa.tracing")

_langfuse_client = None

def get_langfuse_client() -> Optional["Langfuse"]:
    global _langfuse_client
    if not LANGFUSE_AVAILABLE:
        return None
    if _langfuse_client is not None:
        return _langfuse_client
    
    config = load_config()
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY") or config.get("langfuse_public_key")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY") or config.get("langfuse_secret_key")
    host = os.getenv("LANGFUSE_HOST") or config.get("langfuse_host", "https://cloud.langfuse.com")
    
    if not public_key or not secret_key:
        log.debug("Langfuse credentials not configured; tracing disabled")
        return None
    
    try:
        _langfuse_client = Langfuse(
            public_key=public_key,
            secret_key=secret_key,
            host=host
        )
        log.info("Langfuse client initialized")
        return _langfuse_client
    except Exception as e:
        log.warning(f"Failed to initialize Langfuse client: {e}")
        return None


def count_tokens(text: str) -> int:
    """Rough token count approximation (4 chars ~= 1 token)."""
    return max(1, len(text) // 4)


def prompt_hash(prompt: str) -> str:
    """Generate short hash of prompt for trace ID."""
    return hashlib.md5(prompt.encode()).hexdigest()[:12]


def trace_llm_call(model: str, prompt: str, metadata: Optional[Dict[str, Any]] = None):
    """
    Decorator to trace LLM/VLM calls with Langfuse.
    
    Usage:
        @trace_llm_call("nemotron-3-ultra", prompt, {"agent": "scriptwriter"})
        def call_nim_llm(...):
            ...
    """
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            client = get_langfuse_client()
            if client is None:
                return func(*args, **kwargs)
            
            trace_id = prompt_hash(prompt)
            span = client.trace(name=f"llm_{model.replace('/', '_')}", id=trace_id)
            generation = span.generation(
                name=func.__name__,
                model=model,
                input=prompt,
                metadata={"agent": metadata.get("agent") if metadata else func.__module__, **(metadata or {})}
            )
            
            start = time.time()
            try:
                result = func(*args, **kwargs)
                output_text = str(result)[:2000] if result else ""
                generation.end(
                    output=output_text,
                    usage={
                        "input": count_tokens(prompt),
                        "output": count_tokens(output_text)
                    }
                )
                return result
            except Exception as e:
                generation.end(level="ERROR", status_message=str(e))
                raise
            finally:
                generation.update(end_time=time.time() - start)
        return wrapper
    return decorator


def trace_llm_call_async(model: str, prompt: str, metadata: Optional[Dict[str, Any]] = None):
    """Async version of trace_llm_call for async functions."""
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            client = get_langfuse_client()
            if client is None:
                return await func(*args, **kwargs)
            
            trace_id = prompt_hash(prompt)
            span = client.trace(name=f"llm_{model.replace('/', '_')}", id=trace_id)
            generation = span.generation(
                name=func.__name__,
                model=model,
                input=prompt,
                metadata={"agent": metadata.get("agent") if metadata else func.__module__, **(metadata or {})}
            )
            
            start = time.time()
            try:
                result = await func(*args, **kwargs)
                output_text = str(result)[:2000] if result else ""
                generation.end(
                    output=output_text,
                    usage={
                        "input": count_tokens(prompt),
                        "output": count_tokens(output_text)
                    }
                )
                return result
            except Exception as e:
                generation.end(level="ERROR", status_message=str(e))
                raise
            finally:
                generation.update(end_time=time.time() - start)
        return wrapper
    return decorator


class CostTracker:
    """Tracks token usage and estimated costs per request and aggregated."""
    
    def __init__(self):
        self._request_costs = []
        self._pricing = {
            "nemotron-3-ultra": {"input": 0.0001, "output": 0.0003},  # per 1K tokens (example)
            "nemotron-4-340b": {"input": 0.0005, "output": 0.0015},
            "llama-3.1-405b": {"input": 0.0025, "output": 0.0025},
            "llama-3.1-70b": {"input": 0.0009, "output": 0.0009},
            "gpt-4o": {"input": 0.005, "output": 0.015},
            "gpt-4o-mini": {"input": 0.00015, "output": 0.0006},
            "claude-3.5-sonnet": {"input": 0.003, "output": 0.015},
        }
    
    def record(self, model: str, input_tokens: int, output_tokens: int, metadata: Optional[Dict[str, Any]] = None) -> float:
        """Record a request and return estimated cost in USD."""
        pricing = self._pricing.get(model, {"input": 0.0001, "output": 0.0003})
        cost = (input_tokens / 1000) * pricing["input"] + (output_tokens / 1000) * pricing["output"]
        
        entry = {
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": cost,
            "timestamp": time.time(),
            "metadata": metadata or {}
        }
        self._request_costs.append(entry)
        return cost
    
    def get_total_cost(self) -> float:
        return sum(e["estimated_cost_usd"] for e in self._request_costs)
    
    def get_total_tokens(self) -> tuple[int, int]:
        input_total = sum(e["input_tokens"] for e in self._request_costs)
        output_total = sum(e["output_tokens"] for e in self._request_costs)
        return input_total, output_total
    
    def get_summary(self) -> Dict[str, Any]:
        by_model = {}
        for entry in self._request_costs:
            m = entry["model"]
            if m not in by_model:
                by_model[m] = {"requests": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
            by_model[m]["requests"] += 1
            by_model[m]["input_tokens"] += entry["input_tokens"]
            by_model[m]["output_tokens"] += entry["output_tokens"]
            by_model[m]["cost_usd"] += entry["estimated_cost_usd"]
        
        return {
            "total_requests": len(self._request_costs),
            "total_cost_usd": self.get_total_cost(),
            "total_tokens": self.get_total_tokens(),
            "by_model": by_model
        }
    
    def reset(self):
        self._request_costs.clear()


_global_cost_tracker = CostTracker()

def get_cost_tracker() -> CostTracker:
    return _global_cost_tracker


def log_cost_summary():
    """Log aggregated cost summary to logger."""
    summary = _global_cost_tracker.get_summary()
    log.info(f"Cost Summary: {summary['total_requests']} requests, "
             f"${summary['total_cost_usd']:.4f}, "
             f"{summary['total_tokens'][0]} in / {summary['total_tokens'][1]} out tokens")
    for model, stats in summary["by_model"].items():
        log.info(f"  {model}: {stats['requests']} reqs, ${stats['cost_usd']:.4f}, "
                 f"{stats['input_tokens']} in / {stats['output_tokens']} out")


def flush_langfuse():
    """Flush Langfuse client to ensure all traces are sent."""
    client = get_langfuse_client()
    if client:
        try:
            client.flush()
        except Exception as e:
            log.warning(f"Langfuse flush failed: {e}")