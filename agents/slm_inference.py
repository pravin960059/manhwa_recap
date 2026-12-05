"""
SLM Inference Wrapper for local GGUF models (llama.cpp).
Supports Phi-4-mini, Gemma-3-4B, SmolLM2-1.7B.
"""
import os
import logging
from typing import Dict, Optional, Any, List
from functools import lru_cache

from agents.common import load_config, get_logger

log = get_logger("slm_inference")


class SLMEngine:
    """Manages local SLM models via llama.cpp."""
    
    _instances: Dict[str, Any] = {}
    
    # Model configurations
    MODEL_CONFIGS = {
        "phi-4-mini": {
            "filename": "phi-4-mini.Q4_K_M.gguf",
            "repo_id": "microsoft/phi-4-mini-gguf",
            "context_size": 4096,
            "threads": 4,
        },
        "gemma-3-4b": {
            "filename": "gemma-3-4b.Q4_K_M.gguf",
            "repo_id": "google/gemma-3-4b-gguf",
            "context_size": 8192,
            "threads": 4,
        },
        "smollm2-1.7b": {
            "filename": "smollm2-1.7b.Q4_K_M.gguf",
            "repo_id": "HuggingFaceTB/smollm2-1.7b-gguf",
            "context_size": 8192,
            "threads": 4,
        },
    }
    
    @classmethod
    def get(cls, model_name: str = "phi-4-mini") -> Optional[Any]:
        """Get or create SLM engine instance."""
        if model_name in cls._instances:
            return cls._instances[model_name]
        
        config = load_config()
        model_path = config.get("slm_models", {}).get(model_name)
        
        if not model_path or not os.path.exists(model_path):
            log.warning(f"SLM model {model_name} not found at {model_path}")
            return None
        
        try:
            from llama_cpp import Llama
            
            model_config = cls.MODEL_CONFIGS.get(model_name, {})
            context_size = model_config.get("context_size", 4096)
            threads = model_config.get("threads", 4)
            
            log.info(f"Loading SLM {model_name} from {model_path} (ctx={context_size}, threads={threads})")
            
            instance = Llama(
                model_path=model_path,
                n_ctx=context_size,
                n_threads=threads,
                n_gpu_layers=0,  # CPU for now; NPU later
                verbose=False,
                use_mlock=True,
            )
            
            cls._instances[model_name] = instance
            log.info(f"SLM {model_name} loaded successfully")
            return instance
            
        except ImportError:
            log.error("llama-cpp-python not installed. Install with: pip install llama-cpp-python")
            return None
        except Exception as e:
            log.error(f"Failed to load SLM {model_name}: {e}")
            return None
    
    @classmethod
    def generate(
        cls,
        model_name: str,
        prompt: str,
        task_type: str = "general",
        max_tokens: int = 512,
        temperature: float = 0.1,
        **kwargs
    ) -> Optional[str]:
        """Generate text using local SLM."""
        engine = cls.get(model_name)
        if engine is None:
            return None
        
        # Task-specific prompt templates
        templates = {
            "ocr_cleanup": (
                "Fix OCR errors in this manhwa panel text. Keep names exact. "
                "Output only corrected text:\n{text}"
            ),
            "entity_extraction": (
                "Extract character names and entities from this panel. "
                "Output JSON: {{\"characters\": [], \"locations\": [], \"items\": []}}\nText: {text}"
            ),
            "panel_classification": (
                "Classify this panel: action|dialogue|establishing|reaction|splash. "
                "Output only the label.\nDescription: {text}"
            ),
            "script_generation": (
                "You are a manhwa recap scriptwriter. Write engaging narration for these panels. "
                "Use character names, be witty and sarcastic. Output JSON with script array.\nPanels: {text}"
            ),
            "general": "{text}",
        }
        
        template = templates.get(task_type, templates["general"])
        formatted_prompt = template.format(text=prompt)
        
        try:
            output = engine(
                formatted_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=0.9,
                stop=["\n\n", "```", "Output:", "Result:"],
                **kwargs
            )
            
            if output and "choices" in output and output["choices"]:
                text = output["choices"][0]["text"].strip()
                return text
            
            return None
            
        except Exception as e:
            log.error(f"SLM generation failed for {model_name}: {e}")
            return None
    
    @classmethod
    def generate_with_messages(
        cls,
        model_name: str,
        messages: List[Dict[str, str]],
        max_tokens: int = 512,
        temperature: float = 0.1,
    ) -> Optional[str]:
        """Generate using chat format messages."""
        engine = cls.get(model_name)
        if engine is None:
            return None
        
        try:
            output = engine.create_chat_completion(
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=0.9,
            )
            
            if output and "choices" in output and output["choices"]:
                return output["choices"][0]["message"]["content"].strip()
            
            return None
            
        except Exception as e:
            log.error(f"SLM chat generation failed for {model_name}: {e}")
            return None


def get_slm_engine(model_name: str = "phi-4-mini") -> Optional[SLMEngine]:
    """Get SLM engine instance."""
    return SLMEngine.get(model_name)


if __name__ == "__main__":
    # Test if model exists
    config = load_config()
    for model, path in config.get("slm_models", {}).items():
        exists = os.path.exists(path)
        print(f"{model}: {path} - {'FOUND' if exists else 'MISSING'}")