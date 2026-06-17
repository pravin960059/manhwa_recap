"""Shared configuration helpers for all agents."""
import json
import os
import re

try:
    import dotenv
    dotenv.load_dotenv()
except ImportError:
    pass

CONFIG_PATH = "config/settings.json"
_config_cache = None


def load_config(use_cache=True):
    """Return the settings dict from config/settings.json."""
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
    """Force re-read from disk on next load_config() call."""
    global _config_cache
    _config_cache = None


def get_workspace_dir():
    return load_config().get("active_project_dir", "workspace")


def get_project_dir(project, chapter):
    safe = re.sub(r'[<>:"/\\|?*]', '_', str(project)).strip()
    return os.path.join("workspace", "projects", safe, f"chapter_{chapter}")


def get_api_key(config=None):
    """Resolve NIM API key from env -> config."""
    if config is None:
        config = load_config()
    return (
        os.environ.get("NIM_API_KEY")
        or os.environ.get("NVIDIA_API_KEY")
        or config.get("nim_api_key")
    )
