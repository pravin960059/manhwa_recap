# Plan: NIM Decision-Authority Layer (Multi-Model Ensemble + Image Analyzer)

**Date:** 2026-06-07
**Scope:** New module `agents/nim_decision.py` + thin call-sites in `agent1_extractor.py` (image analyzer), `agent2_scriptwriter.py` (script rephrasing), `agent5_compiler.py` (effect selection), and `config/settings.json` (decision knobs).
**Out of scope:** TTS, subtitles, YouTube upload, project/frame state refactor (covered in separate plans).

---

## 0. Content-Fidelity Rule (locked-in)

> The NIM decision layer is a **rephraser and a judge** — never an author. For any text-producing decision, the candidate response must overlap with the OCR'd source text from `agent1_extractor.py`. For any image-scoring decision, the candidate is scoring an existing panel crop, never generating a new image.
>
> If no candidate meets the overlap / score threshold, the decision is **escalated to HITL** (web UI shows a "needs review" badge in the timeline + content panel) rather than auto-falling-back to an invented line.

Enforced by:
1. **Token-overlap guard** in `agents/nim_decision.py` (Jaccard ≥ 0.30 on content words, or sentence-embedding cosine ≥ 0.55 with a sentence-transformer model). Below threshold → HITL.
2. **Source-pin in the prompt**: every text-decision prompt is built as `<OCR_SOURCE>\n---\n<TASK>: rephrase the source. Do not add new information.` Models are graded on adherence to the source.
3. **Audit log**: every decision writes to `workspace/decision_log.jsonl` (append-only) with `{task, source_hash, candidates, judge, winner, scores, overlap_ratio, timestamp, model_ids}`.

---

## 1. Goal

Replace the current single-model NIM call pattern with a **multi-model ensemble that votes on the best candidate**. The layer also hosts the **image-analyzer** (best-panel-pic scoring) that `agent1_extractor.py` and `agent5_compiler.py` need.

Single entry point:

```python
from agents.nim_decision import NimDecision

nd = NimDecision.from_settings()                          # 1) audits /v1/models at boot
script = nd.decide_text(task="rephrase", source=ocr, ...)  # 2) ensembles 2-3 models, votes
panel  = nd.decide_image(task="best_panel", candidates=...)# 3) image scoring ensemble
```

`nd` is a module-level singleton (lazy-initialised); no per-call setup cost.

---

## 2. Current Behaviour (baseline)

- Single model call per agent: `agent2_scriptwriter.py` → `meta/llama-3.3-70b-instruct`; `agent1_extractor.py` → `meta/llama-3.2-11b-vision-instruct` for VLM-assisted panel scoring (rarely used today).
- `nim_api_key` hardcoded in `config/settings.json` (CRIT-1 in audit).
- No model audit at startup — model is assumed to be reachable.
- No retry, no cost cap, no audit log.
- 8-step tool-use loop in `agent2_scriptwriter.py` is fragile (MED-6 in audit) because the LLM can return an empty tool call or call the wrong tool; no second opinion.
- Image scoring: the VLM branch exists in `agent1_extractor.py` but is gated behind a config flag and has no validation that the output is a parseable score.

---

## 3. New Architecture

### 3.1 Module: `agents/nim_decision.py`

```python
class NimDecision:
    @classmethod
    def from_settings(cls, settings: dict | None = None) -> "NimDecision": ...

    def audit_models(self) -> list[ModelInfo]: ...          # GET /v1/models, cache
    def rank_candidates(self, models: list[str]) -> list[str]: ...
                                # prefer 70B-class for text, 11B+VLMs for image
                                # respect cost tier from config

    def decide_text(
        self,
        task: str,                  # "rephrase" | "style" | "hook" | "judge"
        source: str,                # OCR text (required, raises if empty)
        prompt: str,                # task-specific prompt
        candidate_models: list[str] | None = None,  # default top-2 text models
        max_tokens: int = 600,
        temperature: float = 0.4,
        overlap_min: float = 0.30,  # below this → HITL
    ) -> DecisionResult: ...

    def decide_image(
        self,
        task: str,                  # "best_panel" | "quality_score"
        candidates: list[ImageCandidate],  # paths + metadata
        candidate_models: list[str] | None = None,  # default top-2 VLMs
    ) -> ImageDecisionResult: ...

    def daily_token_used(self) -> int: ...                 # from decision_log.jsonl
    def daily_token_remaining(self) -> int: ...
```

### 3.2 Model audit at boot

```python
def audit_models(self) -> list[ModelInfo]:
    resp = httpx.get(
        f"{base_url}/models",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=10,
    )
    resp.raise_for_status()
    models = [ModelInfo(**m) for m in resp.json()["data"]]
    self._cache["models"] = models
    return models
```

`ModelInfo` carries: `id`, `capabilities` (chat / vision / embedding), `context_window`, `cost_tier` (from a small static table mapping model id → cost).

If `/v1/models` is unreachable, the layer falls back to the hardcoded list in `config/settings.json` (`nim.decision_fallback_models`) and emits a WARNING log.

### 3.3 Candidate ranking

```python
TEXT_MODEL_PREFERENCE = [
    "meta/llama-3.3-70b-instruct",
    "meta/llama-3.1-70b-instruct",
    "nvidia/llama-3.1-nemotron-70b-instruct",
    "mistralai/mistral-large-2-instruct",
]
IMAGE_MODEL_PREFERENCE = [
    "meta/llama-3.2-11b-vision-instruct",
    "nvidia/llama-3.1-nemotron-nano-vl-8b-v1",
    "google/gemma-3-27b-it",
]
```

`rank_candidates()` intersects preference with `audit_models()` and returns the top-N. Default N is 2 for text, 2 for image (configurable; max 3 to bound cost).

### 3.4 Text decision — parallel call + LLM-as-judge

```python
async def decide_text(self, task, source, prompt, ...):
    candidates = await asyncio.gather(*[
        self._call_text(m, prompt, source, ...) for m in self.candidate_models
    ])
    # Per-candidate overlap with source
    scored = []
    for c in candidates:
        overlap = jaccard_content_words(c.text, source)
        scored.append({**c, "overlap": overlap})
    # LLM-as-judge: a 3rd call to a separate model grades the top-2 by a rubric
    judge = await self._judge(
        judge_model=self._judge_model(),
        source=source,
        candidates=[s for s in scored if s.overlap >= overlap_min],
        rubric="faithfulness, hook_strength, natural_flow, brevity",
    )
    winner = max(judge.scores, key=lambda s: s.total)
    self._log_decision(...)
    return DecisionResult(text=winner.text, winner_model=winner.model, scores=judge.scores, ...)
```

If **zero candidates** pass `overlap_min`, raise `HitlRequired` with the candidates attached; the caller (e.g. `agent2_scriptwriter.py`) catches it and marks the scene as `needs_review`.

If **all candidates** fail identically (model outage), raise `NimUnavailable`; caller can fall back to last-known-good cache or surface a fatal error.

### 3.5 Image decision — best-pic scoring

```python
def decide_image(self, task, candidates, ...):
    """Score each candidate with N VLM models, take mean+max score, pick top."""
    scores = {c.path: [] for c in candidates}
    for model in self.candidate_models:
        for c in candidates:
            raw = self._call_image(model, c.path, task_prompt=task)
            score = parse_score(raw)         # float in [0,1]
            scores[c.path].append(score)
    summary = {p: {"mean": np.mean(s), "max": np.max(s), "votes": len(s)} for p, s in scores.items()}
    winner = max(summary, key=lambda p: (summary[p]["mean"], summary[p]["max"]))
    return ImageDecisionResult(path=winner, scores=summary, ...)
```

Used by:
- `agent1_extractor.py`: after cropping all panels for a page, score them and keep the best per panel index.
- `agent5_compiler.py`: optional second-pass — re-score each panel crop with the NIM VLM before the blur-bg filter chain, and reject any below `image.min_panel_score` (default 0.45).

### 3.6 Cost guard

```jsonc
"nim": {
  "decision_max_tokens_per_call": 800,
  "decision_daily_token_cap": 200000,
  "decision_overlap_min": 0.30,
  "decision_judge_model": "nvidia/llama-3.1-nemotron-70b-instruct",
  "decision_text_candidate_count": 2,
  "decision_image_candidate_count": 2,
  "decision_fallback_models": [
    "meta/llama-3.3-70b-instruct",
    "meta/llama-3.2-11b-vision-instruct"
  ]
}
```

`decide_text()` checks `daily_token_remaining()` before each ensemble; if below the cost of the next call, it short-circuits to the best single model (no ensemble) and emits a WARNING.

### 3.7 Decision log

Append-only JSONL at `workspace/decision_log.jsonl`. One line per `decide_text` / `decide_image` call:

```json
{"ts":"2026-06-07T12:34:56Z","task":"rephrase","source_hash":"sha256:...","candidates":[{"model":"meta/llama-3.3-70b-instruct","text":"...","overlap":0.42},{"model":"nvidia/llama-3.1-nemotron-70b-instruct","text":"...","overlap":0.38}],"judge_model":"...","winner":"meta/llama-3.3-70b-instruct","tokens_in":1240,"tokens_out":380,"cost_tier":"high","outcome":"ok"}
```

Rotated daily by `rotate_decision_log()` (called from `orchestrator.py` on the first run of each day; keeps the last 30 days).

---

## 4. Code Changes (file-by-file)

### 4.1 NEW: `agents/nim_decision.py`

- Async client (`httpx.AsyncClient`).
- In-process LRU cache for `/v1/models` (TTL 1 h).
- Pure-function overlap scorer (no model dep).
- Module-level singleton via `nim_decision_singleton()`.

### 4.2 `agents/agent2_scriptwriter.py`

- Replace the direct `nim_llm_model` call with `nim_decision_singleton().decide_text(task="rephrase", source=ocr, prompt=...)`.
- Wrap each scene in a `try/except HitlRequired`; on hitl, write `[NEEDS REVIEW]` to `final_script.txt` and set the scene status in `video.json` to `needs_review`.
- Delete the 8-step tool-use loop (replaced by the ensemble's structured output). Closes MED-6.

### 4.3 `agents/agent1_extractor.py`

- After `panel_cropper.py` produces crops, call `nim_decision_singleton().decide_image(task="best_panel", candidates=[...])` to pick the best crop per panel index.
- New flag `image_analyzer.enabled` (default true); when false, falls back to the largest-crop heuristic.
- Closes the empty-OCR fallback (MED-5) by making the image-analyzer score the source of truth.

### 4.4 `agents/agent5_compiler.py`

- Optional second-pass image scoring before the blur-bg filter chain (gated by `image_analyzer.pre_compile_score`).
- No direct LLM calls; the script is already text on disk.

### 4.5 `agents/orchestrator.py`

- On boot, call `nim_decision_singleton().audit_models()`; if unreachable, log a warning and continue with the fallback list.
- On the first run of each day, call `rotate_decision_log()`.
- The `while True` poll (CRIT-4) is **not changed here** — covered by the Project/Video/Frame state refactor plan (PLAN-003).

### 4.6 `config/settings.json` (additive)

Adds the `nim.decision_*` block from §3.6 above. No keys removed.

---

## 5. Verification

| Check | How |
|---|---|
| `/v1/models` audit works | With network enabled, `audit_models()` returns ≥ 1 model. With network disabled, the fallback list is used and a warning is logged. |
| Ensemble returns a winner | For 10 sample OCR scenes, `decide_text()` returns a `DecisionResult` with `text` non-empty and `winner_model` from the candidate list. |
| Overlap guard fires | A scene with deliberately unrelated text (e.g. "Hello world, the weather is nice") triggers `HitlRequired` because overlap with the OCR source is < 0.30. |
| Judge disagreement logged | When the two candidate scores differ by > 0.20, the log entry's `judge_rationale` is non-empty. |
| Image scoring is deterministic | Re-running `decide_image()` with the same candidates and same model list returns the same winner. |
| Cost guard short-circuits | With `decision_daily_token_cap=1000`, after 2 calls the third returns the single-model path (verifiable by `winner_model` being the same as `candidate_models[0]` and a warning in the log). |
| Decision log shape | Each line of `decision_log.jsonl` is valid JSON with the required keys. |
| No invented content | For 20 mock scenes, the rephrased text has Jaccard ≥ 0.30 against the source. Fails fast otherwise. |
| Daily log rotation | After 25 hours, `workspace/decision_log.2026-06-06.jsonl` exists and current `decision_log.jsonl` is empty. |

Add a new `verify_decision_layer.py` next to `verify_manhwa_pipeline.py`; it runs the audit + 10 text decisions + 5 image decisions against a mocked NIM server (`respx`).

---

## 6. Open Questions (need user confirmation)

1. **NIM ensemble size** — text: 2 or 3 candidates? Default: **2** (balances quality + cost).
2. **Image scoring cost** — NIM VLM calls add ~0.5 s per panel. For a 30-panel chapter, that's 15 s. Acceptable? Default: yes, gated by `image_analyzer.enabled`.
3. **HITL escalation channel** — when overlap fails, do we (a) mark scene `needs_review` in `video.json` and continue, or (b) **halt the pipeline** until a human resolves? Default: **(a) mark + continue**, surfaced in the new web UI's content panel.
4. **Judge model** — same family as candidates, or separate (e.g. a 4th model)? Default: separate (`nvidia/llama-3.1-nemotron-70b-instruct`).
5. **Sentence-transformer dep** — for the semantic overlap fallback, add `sentence-transformers` (~250 MB) or use a lightweight token-overlap-only check? Default: **token-overlap only** (no new heavy dep).

---

## 7. Stage Gates

| Gate | Pass criteria |
|---|---|
| G1 — Module boots | `from agents.nim_decision import nim_decision_singleton; nd = nim_decision_singleton(); nd.audit_models()` exits 0. |
| G2 — Mock NIM server | `verify_decision_layer.py` passes 15/15 assertions. |
| G3 — Backward compat | With `nim.decision_text_candidate_count=1`, behaviour is single-model (existing); an A/B test on 5 chapters shows no regression in human-rated script quality. |
| G4 — Content-fidelity | For 20 mock scenes, every `decide_text()` output has Jaccard ≥ 0.30 against the OCR source OR raises `HitlRequired`. |
| G5 — Cost guard | Daily token cap enforced; `daily_token_used()` matches the cap. |

G4 is the test that protects the "content from manhwa only" rule end-to-end.

---

## 8. Rollout

1. Land `agents/nim_decision.py` with the `NimDecision` class + decision log + cost guard.
2. Land the `nim.decision_*` config keys (defaults from §3.6).
3. Wire `agent2_scriptwriter.py` to use the new layer behind the `nim.decision_enabled` flag (default true).
4. Wire `agent1_extractor.py` to use the image analyzer behind the `image_analyzer.enabled` flag (default true).
5. Add `verify_decision_layer.py` and pass G1–G5.
6. Flip the defaults and remove the legacy single-model call sites in a follow-up PR.
