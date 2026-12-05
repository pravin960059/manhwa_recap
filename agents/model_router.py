"""
Model Router for SLM/LLM cascading with circuit breaker.
Routes tasks to appropriate model based on confidence scoring.
"""
import os
import logging
import json
import math
from typing import Dict, List, Tuple, Optional, Any
from dataclasses import dataclass, field
from collections import defaultdict
from enum import Enum

from agents.common import load_config, get_logger

log = get_logger("model_router")


class ModelTier(Enum):
    """Model capability tiers."""
    SLM = "slm"          # Small Language Models (Phi-4-mini, Gemma-3-4B)
    LLM = "llm"          # Large Language Models (Nemotron-3-Ultra, Llama-3.3-70B)
    VLM = "vlm"          # Vision Language Models (Llama-3.2-11B-Vision, Nemotron-Nano-VL)


@dataclass
class RouterDecision:
    """Result of model routing decision."""
    selected_model: str
    tier: ModelTier
    confidence: float
    reasoning: str
    fallback_model: Optional[str] = None


class ModelRouter:
    """
    Routes tasks to appropriate models with confidence scoring and circuit breaker.
    
    Task-to-model mapping:
    - ocr_cleanup: Phi-4-mini (SLM) -> Nemotron-3-Ultra (LLM)
    - entity_extraction: Phi-4-mini (SLM) -> Nemotron-3-Ultra (LLM)
    - panel_classification: Phi-4-mini (SLM) -> Gemma-3-4B (SLM) -> Nemotron-3-Ultra (LLM)
    - script_generation: Nemotron-3-Ultra (LLM) -> Llama-3.3-70B (LLM)
    - visual_description: Llama-3.2-11B-Vision (VLM) -> Nemotron-Nano-VL (VLM)
    """
    
    TASK_MODELS: Dict[str, List[Tuple[str, ModelTier]]] = {
        "ocr_cleanup": [
            ("phi-4-mini", ModelTier.SLM),
            ("gemma-3-4b", ModelTier.SLM),
            ("llama-3.3-70b", ModelTier.LLM),
        ],
        "entity_extraction": [
            ("phi-4-mini", ModelTier.SLM),
            ("gemma-3-4b", ModelTier.SLM),
            ("llama-3.3-70b", ModelTier.LLM),
        ],
        "panel_classification": [
            ("phi-4-mini", ModelTier.SLM),
            ("gemma-3-4b", ModelTier.SLM),
            ("llama-3.3-70b", ModelTier.LLM),
        ],
        "script_generation": [
            ("llama-3.3-70b", ModelTier.LLM),
        ],
        "visual_description": [
            ("nemotron-nano-vl", ModelTier.VLM),
        ],
        "action_scriptwriting": [
            ("llama-3.3-70b", ModelTier.LLM),
        ],
        "emotional_scriptwriting": [
            ("llama-3.3-70b", ModelTier.LLM),
        ],
        "chapter_analysis": [
            ("phi-4-mini", ModelTier.SLM),
            ("llama-3.3-70b", ModelTier.LLM),
        ],
    }
    
    def __init__(self, config: Optional[Dict] = None):
        if config is None:
            config = load_config()
        
        router_config = config.get("model_router", {})
        self.confidence_threshold = router_config.get("confidence_threshold", 0.7)
        self.circuit_breaker_threshold = router_config.get("circuit_breaker_threshold", 3)
        self.slm_tasks = set(router_config.get("slm_tasks", [
            "ocr_cleanup", "entity_extraction", "panel_classification", "chapter_analysis"
        ]))
        
        # Failure tracking for circuit breaker
        self.failure_counts: Dict[str, int] = defaultdict(int)
        
        # Model metadata for confidence scoring
        self.model_info: Dict[str, Dict] = {
            "phi-4-mini": {
                "tier": ModelTier.SLM,
                "context_window": 4096,
                "strengths": ["structured_output", "extraction", "classification"],
                "weaknesses": ["complex_reasoning", "long_context"],
            },
            "gemma-3-4b": {
                "tier": ModelTier.SLM,
                "context_window": 8192,
                "strengths": ["multilingual", "classification"],
                "weaknesses": ["complex_reasoning"],
            },
            "nemotron-3-ultra": {
                "tier": ModelTier.LLM,
                "context_window": 8192,
                "strengths": ["reasoning", "creative_writing", "long_context"],
                "weaknesses": ["cost", "latency"],
            },
            "llama-3.3-70b": {
                "tier": ModelTier.LLM,
                "context_window": 8192,
                "strengths": ["reasoning", "multilingual"],
                "weaknesses": ["cost"],
            },
            "llama-3.2-11b-vision": {
                "tier": ModelTier.VLM,
                "context_window": 4096,
                "strengths": ["visual_understanding", "ocr"],
                "weaknesses": ["text_only_tasks"],
            },
            "nemotron-nano-vl": {
                "tier": ModelTier.VLM,
                "context_window": 2048,
                "strengths": ["fast_vision", "efficient"],
                "weaknesses": ["complex_visual_reasoning"],
            },
        }
    
    def route(
        self,
        task: str,
        prompt: str,
        context: Optional[Dict[str, Any]] = None
    ) -> RouterDecision:
        """
        Select best model for task based on confidence scoring.
        
        Args:
            task: Task type (e.g., "ocr_cleanup", "script_generation")
            prompt: The prompt to be sent to the model
            context: Additional context (known_entities, ocr_quality, etc.)
        
        Returns:
            RouterDecision with selected model and confidence
        """
        if context is None:
            context = {}
        
        candidates = self.TASK_MODELS.get(task, [("nemotron-3-ultra", ModelTier.LLM)])
        
        # Filter out models with open circuit breakers
        available = []
        for model, tier in candidates:
            if self.failure_counts.get(model, 0) >= self.circuit_breaker_threshold:
                log.warning(f"Circuit breaker OPEN for {model} (failures: {self.failure_counts[model]})")
                continue
            available.append((model, tier))
        
        if not available:
            # All models tripped - fallback to most capable
            log.error("All models circuit-broken! Falling back to nemotron-3-ultra")
            return RouterDecision(
                selected_model="nemotron-3-ultra",
                tier=ModelTier.LLM,
                confidence=1.0,
                reasoning="All models circuit-broken; emergency fallback"
            )
        
        # Score each candidate
        best_model = None
        best_confidence = 0.0
        best_reasoning = ""
        
        for model, tier in available:
            confidence = self._score_confidence(model, prompt, context)
            log.debug(f"Model {model} confidence: {confidence:.2f}")
            
            if confidence > best_confidence:
                best_confidence = confidence
                best_model = model
                best_reasoning = f"Selected {model} (confidence: {confidence:.2f})"
        
        # Check threshold
        if best_confidence < self.confidence_threshold:
            # Fallback to most capable available model
            fallback = max(available, key=lambda x: 0 if x[1] == ModelTier.SLM else 1)[0]
            log.info(f"Confidence {best_confidence:.2f} below threshold {self.confidence_threshold}; falling back to {fallback}")
            return RouterDecision(
                selected_model=fallback,
                tier=self.model_info.get(fallback, {}).get("tier", ModelTier.LLM),
                confidence=best_confidence,
                reasoning=f"Low confidence ({best_confidence:.2f}); fell back to {fallback}",
                fallback_model=best_model
            )
        
        return RouterDecision(
            selected_model=best_model,
            tier=self.model_info.get(best_model, {}).get("tier", ModelTier.LLM),
            confidence=best_confidence,
            reasoning=best_reasoning
        )
    
    def _score_confidence(self, model: str, prompt: str, context: Dict[str, Any]) -> float:
        """
        Score confidence for a model on this task.
        
        Factors:
        1. Prompt entropy (structured, short prompts -> higher SLM confidence)
        2. Entity density in context (known entities -> higher SLM confidence)
        3. OCR quality proxy (if available)
        4. Task-model affinity
        """
        info = self.model_info.get(model, {})
        tier = info.get("tier", ModelTier.LLM)
        
        # Base confidence by tier
        if tier == ModelTier.SLM:
            base = 0.6
        elif tier == ModelTier.VLM:
            base = 0.7
        else:
            base = 0.9
        
        # 1. Prompt entropy scoring
        tokens = prompt.split()
        if len(tokens) > 0:
            # Calculate normalized entropy
            from collections import Counter
            import math
            freq = Counter(tokens)
            probs = [c/len(tokens) for c in freq.values()]
            entropy = -sum(p * math.log2(p) for p in probs if p > 0)
            # Normalize: lower entropy = more structured = better for SLM
            entropy_score = min(1.0, max(0.0, 1.0 - entropy / 10.0))
        else:
            entropy_score = 0.5
        
        # 2. Entity density
        known_entities = set(context.get("known_characters", []))
        mentioned = sum(1 for e in known_entities if e.lower() in prompt.lower())
        entity_score = min(1.0, mentioned / max(1, len(known_entities) * 0.3)) if known_entities else 0.5
        
        # 3. OCR quality proxy
        ocr_quality = context.get("ocr_quality", 0.5)
        
        # 4. Task-model affinity
        strengths = info.get("strengths", [])
        weaknesses = info.get("weaknesses", [])
        
        task_keywords = {
            "ocr_cleanup": ["extraction", "structured_output"],
            "entity_extraction": ["extraction", "structured_output"],
            "panel_classification": ["classification", "structured_output"],
            "script_generation": ["creative_writing", "reasoning", "long_context"],
            "visual_description": ["visual_understanding", "ocr"],
        }
        
        # Find which task this prompt likely is
        task_affinity = 0.0
        for task_key, keywords in task_keywords.items():
            if any(k in " ".join(strengths) for k in keywords):
                task_affinity = 0.2
                break
        
        # Weighted combination
        confidence = (
            0.4 * base +
            0.2 * entropy_score +
            0.2 * entity_score +
            0.1 * ocr_quality +
            0.1 * task_affinity
        )
        
        # Penalize if model weakness matches task
        task_hints = prompt.lower()
        for weakness in weaknesses:
            if weakness in task_hints:
                confidence *= 0.7
                break
        
        return min(1.0, max(0.0, confidence))
    
    def record_failure(self, model: str):
        """Record a failure for circuit breaker."""
        self.failure_counts[model] += 1
        log.warning(f"Model {model} failure recorded. Count: {self.failure_counts[model]}")
        
        if self.failure_counts[model] >= self.circuit_breaker_threshold:
            log.error(f"CIRCUIT BREAKER TRIPPED for {model} after {self.failure_counts[model]} failures")
    
    def record_success(self, model: str):
        """Record a success, resetting failure count."""
        if self.failure_counts.get(model, 0) > 0:
            self.failure_counts[model] = 0
            log.debug(f"Model {model} failure count reset after success")
    
    def get_status(self) -> Dict[str, Any]:
        """Get router status for monitoring."""
        return {
            "failure_counts": dict(self.failure_counts),
            "circuit_breaker_threshold": self.circuit_breaker_threshold,
            "confidence_threshold": self.confidence_threshold,
            "open_circuits": [
                m for m, c in self.failure_counts.items() 
                if c >= self.circuit_breaker_threshold
            ]
        }


# Global router instance
_router_instance: Optional[ModelRouter] = None


def get_router(config: Optional[Dict] = None) -> ModelRouter:
    """Get or create global router instance."""
    global _router_instance
    if _router_instance is None:
        _router_instance = ModelRouter(config)
    return _router_instance


def route_and_generate(
    task: str,
    prompt: str,
    context: Optional[Dict] = None,
    **generate_kwargs
) -> Tuple[Optional[str], RouterDecision]:
    """
    Convenience function: route task and generate response.
    
    Returns:
        (generated_text, RouterDecision)
    """
    router = get_router()
    decision = router.route(task, prompt, context)
    
    # Try SLM first if selected
    if decision.tier == ModelTier.SLM:
        try:
            from agents.slm_inference import SLMEngine
            result = SLMEngine.generate(
                decision.selected_model,
                prompt,
                task_type=task,
                max_tokens=generate_kwargs.get("max_tokens", 512),
                temperature=generate_kwargs.get("temperature", 0.1),
            )
            if result:
                router.record_success(decision.selected_model)
                return result, decision
        except Exception as e:
            log.warning(f"SLM generation failed for {decision.selected_model}: {e}")
        
        # SLM failed, fall back to LLM
        router.record_failure(decision.selected_model)
        # Re-route to get fallback
        decision = router.route(task, prompt, context)
    
    # For LLM/VLM, return decision info (actual call happens in agents)
    return f"[Routed to {decision.selected_model} (tier={decision.tier.value}, conf={decision.confidence:.2f})]", decision


if __name__ == "__main__":
    # Test router
    router = ModelRouter()
    
    # Test cases
    test_cases = [
        ("ocr_cleanup", "Fix: Jinwoo enterd the dungeon", {"known_characters": ["Jinwoo"]}),
        ("entity_extraction", "Panel: Jinwoo and Beru fighting", {"known_characters": ["Jinwoo", "Beru"]}),
        ("script_generation", "Write engaging narration for 30 panels...", {}),
        ("panel_classification", "Classify: action|dialogue|establishing", {}),
    ]
    
    for task, prompt, ctx in test_cases:
        decision = router.route(task, prompt, ctx)
        print(f"\nTask: {task}")
        print(f"  Model: {decision.selected_model} ({decision.tier.value})")
        print(f"  Confidence: {decision.confidence:.2f}")
        print(f"  Reasoning: {decision.reasoning}")
    
    # Test circuit breaker
    print("\n--- Circuit Breaker Test ---")
    for _ in range(4):
        router.record_failure("phi-4-mini")
    
    decision = router.route("ocr_cleanup", "test", {})
    print(f"After phi-4-mini circuit break: {decision.selected_model}")