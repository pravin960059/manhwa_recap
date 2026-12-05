import json
import os
import re
import shutil
import logging
import sys
import time
import hashlib
from datetime import datetime

try:
    import dotenv
    dotenv.load_dotenv()
except ImportError:
    pass

CONFIG_PATH = "config/settings.json"
_config_cache = None

_LOG = None

def get_logger(name="manhwa"):
    global _LOG
    if _LOG is not None:
        return _LOG
    _LOG = logging.getLogger(name)
    _LOG.setLevel(logging.DEBUG)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)
    _LOG.addHandler(ch)
    log_dir = "workspace/logs"
    os.makedirs(log_dir, exist_ok=True)
    fh = logging.FileHandler(os.path.join(log_dir, f"pipeline_{datetime.now().strftime('%Y%m%d')}.log"), encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    _LOG.addHandler(fh)
    return _LOG

def load_config(use_cache=True):
    global _config_cache
    if use_cache and _config_cache is not None:
        return _config_cache
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                _config_cache = json.load(f)
                return _config_cache
        except (json.JSONDecodeError, OSError):
            pass
    return {}

def invalidate_config_cache():
    global _config_cache
    _config_cache = None

def get_workspace_dir():
    return load_config().get("active_project_dir", "workspace")

def get_project_dir(project, chapter):
    safe = re.sub(r'[<>:"/\\|?*]', '_', str(project)).strip()
    return os.path.join("workspace", "projects", safe, f"chapter_{chapter}")

def get_api_key(config=None):
    if config is None:
        config = load_config()
    return (
        os.environ.get("NIM_API_KEY")
        or os.environ.get("NVIDIA_API_KEY")
        or config.get("nim_api_key")
    )

def check_nim_health(config=None):
    if config is None:
        config = load_config()
    if not config.get("enable_nim", True):
        return False
    api_key = get_api_key(config)
    return bool(api_key)

def get_ffmpeg_path():
    for candidate in [
        os.environ.get("FFMPEG_PATH"),
        shutil.which("ffmpeg"),
        "C:\\Users\\pravi\\AppData\\Local\\Microsoft\\WinGet\\Packages\\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\\ffmpeg-8.1.2-full_build\\bin\\ffmpeg.exe",
    ]:
        if candidate and os.path.exists(candidate):
            return candidate
    return "ffmpeg"

def get_ffprobe_path():
    for candidate in [
        os.environ.get("FFPROBE_PATH"),
        shutil.which("ffprobe"),
        "C:\\Users\\pravi\\AppData\\Local\\Microsoft\\WinGet\\Packages\\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\\ffmpeg-8.1.2-full_build\\bin\\ffprobe.exe",
    ]:
        if candidate and os.path.exists(candidate):
            return candidate
    return "ffprobe"

def setup_paths():
    ffmpeg = get_ffmpeg_path()
    ffprobe = get_ffprobe_path()
    ff_dir = os.path.dirname(ffmpeg)
    os.environ["PATH"] = ff_dir + os.pathsep + os.environ.get("PATH", "")
    os.environ["FFMPEG_BINARY"] = ffmpeg
    os.environ["IMAGEIO_FFMPEG_EXE"] = ffmpeg

setup_paths()

# ===== Langfuse Tracing Wrappers =====

try:
    from agents.tracing import trace_llm_call, trace_llm_call_async, get_langfuse_client, get_cost_tracker, log_cost_summary, flush_langfuse
    _TRACING_AVAILABLE = True
except ImportError:
    _TRACING_AVAILABLE = False

def count_tokens(text: str) -> int:
    """Rough token count approximation (4 chars ~= 1 token)."""
    return max(1, len(text) // 4)


def prompt_hash(prompt: str) -> str:
    """Generate short hash of prompt for trace ID."""
    return hashlib.md5(prompt.encode()).hexdigest()[:12]


def _trace_llm_span(client, model: str, prompt: str, messages: list, span_name: str):
    """Internal helper to trace an LLM call via Langfuse."""
    if not _TRACING_AVAILABLE:
        return None, None
    
    langfuse = get_langfuse_client()
    if langfuse is None:
        return None, None
    
    trace_id = prompt_hash(prompt)
    trace = langfuse.trace(name=f"llm_{model.replace('/', '_')}", id=trace_id)
    generation = trace.generation(
        name=span_name,
        model=model,
        input=prompt,
        metadata={"messages_count": len(messages)}
    )
    return langfuse, generation


def call_nim_llm(client, model: str, messages: list, **kwargs):
    """
    Traced wrapper for NIM LLM calls (text-only) with exponential backoff retries.
    Usage: response = call_nim_llm(client, model, messages, max_tokens=4096, temperature=0.3)
    """
    if not messages:
        raise ValueError("messages list cannot be empty")
    
    # Build prompt text for tracing
    prompt_text = "\n".join(f"{m.get('role', '')}: {m.get('content', '')}" for m in messages)
    
    langfuse, generation = _trace_llm_span(client, model, prompt_text, messages, "call_nim_llm")
    
    max_attempts = 4
    delay = 2.0
    last_exception = None
    
    for attempt in range(1, max_attempts + 1):
        start = time.time()
        try:
            req_timeout = kwargs.pop("timeout", 90.0)
            response = client.chat.completions.create(
                model=model, messages=messages, timeout=req_timeout, **kwargs
            )
            content = response.choices[0].message.content or ""
            if generation:
                generation.end(
                    output=content[:2000],
                    usage={
                        "input": count_tokens(prompt_text),
                        "output": count_tokens(content)
                    }
                )
                generation.update(end_time=time.time() - start)
            
            # Track cost
            tracker = get_cost_tracker()
            if tracker:
                tracker.record(model, count_tokens(prompt_text), count_tokens(content))
            
            return response
        except Exception as e:
            last_exception = e
            log = get_logger("common")
            log.warning(f"NIM LLM attempt {attempt}/{max_attempts} failed: {e}")
            if attempt < max_attempts:
                log.info(f"Retrying NIM LLM in {delay:.1f} seconds...")
                time.sleep(delay)
                delay *= 2.0
            else:
                if generation:
                    generation.end(level="ERROR", status_message=str(e))
                raise last_exception


def call_nim_vlm(client, model: str, prompt: str, base64_image: str, **kwargs):
    """
    Traced wrapper for NIM VLM calls (vision + text) with exponential backoff retries.
    Usage: response = call_nim_vlm(client, model, prompt, base64_image, max_tokens=512, temperature=0.2)
    """
    langfuse, generation = _trace_llm_span(client, model, prompt, [{"role": "user", "content": prompt}], "call_nim_vlm")
    
    max_attempts = 4
    delay = 2.0
    last_exception = None
    
    for attempt in range(1, max_attempts + 1):
        start = time.time()
        try:
            req_timeout = kwargs.pop("timeout", 90.0)
            response = client.chat.completions.create(
                model=model,
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}}
                    ]
                }],
                timeout=req_timeout,
                **kwargs
            )
            content = response.choices[0].message.content or ""
            if generation:
                generation.end(
                    output=content[:2000],
                    usage={
                        "input": count_tokens(prompt),
                        "output": count_tokens(content)
                    }
                )
                generation.update(end_time=time.time() - start)
            
            # Track cost
            tracker = get_cost_tracker()
            if tracker:
                tracker.record(model, count_tokens(prompt), count_tokens(content))
            
            return response
        except Exception as e:
            last_exception = e
            log = get_logger("common")
            log.warning(f"NIM VLM attempt {attempt}/{max_attempts} failed: {e}")
            if attempt < max_attempts:
                log.info(f"Retrying NIM VLM in {delay:.1f} seconds...")
                time.sleep(delay)
                delay *= 2.0
            else:
                if generation:
                    generation.end(level="ERROR", status_message=str(e))
                raise last_exception


def flush_tracing():
    """Flush Langfuse client to ensure all traces are sent."""
    if _TRACING_AVAILABLE:
        flush_langfuse()
