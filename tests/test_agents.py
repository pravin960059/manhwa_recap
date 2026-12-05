import uuid
import shutil
import pytest


def test_imports():
    import agents.agent1_extractor
    import agents.agent2_scriptwriter
    import agents.agent_think
    import agents.orchestrator
    import agents.tracing
    import agents.model_router
    import agents.prompt_cache
    import agents.slm_inference
    import agents.common
    import evals.metrics


def test_prompt_cache_roundtrip():
    from agents.prompt_cache import get_prompt_cache
    series = f"test_series_{uuid.uuid4().hex[:8]}"
    try:
        c = get_prompt_cache(series)
        assert c.get("system", "user", "auto") is None
        c.set("system", "user", "cached_result", "auto")
        assert c.get("system", "user", "auto") == "cached_result"
    finally:
        cache_dir = getattr(c, "cache_dir", None)
        if cache_dir:
            shutil.rmtree(cache_dir, ignore_errors=True)


def test_model_router_fallback():
    from agents.model_router import ModelRouter
    r = ModelRouter({})
    assert r.route(task="classify", prompt="anything").tier.value == "llm"


def test_eval_metrics():
    from evals.metrics import EvalResult
    er = EvalResult(panel_id=1, chapter=1, series="test", expected_quality=5)
    assert er.passed is False
