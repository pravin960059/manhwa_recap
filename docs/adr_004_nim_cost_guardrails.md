# ADR-004: NIM Cost Guardrails, Caps, and Fallback Behavior

**Date:** 2026-06-07
**Status:** Proposed
**Deciders:** assistant (authored), user (to ratify)
**Supersedes:** none
**Superseded by:** none
**Related:** ADR-001 (D4 — NIM decision authority), PLAN-002 §0, §3, §5, §6, §7, ADR-005 (observability — the cost-telemetry surface), ADR-003 (decision log rotation is the data feed for cost attribution)

---

## 1. Context

The NIM decision layer (PLAN-002) replaces the single-model 8-step tool-use loop in `agent2_scriptwriter.py` with a multi-model ensemble. The plan's default is **two parallel candidates + a third model as LLM-as-judge** for text, and **two parallel VLM candidates with mean+max voting** for image scoring. Each chapter of ~30 panels now costs roughly:

- **Text (per scene):** 2 candidates × ~600 output tokens = ~1,200 output tokens + ~400 prompt tokens × 2 ≈ ~2,000 tokens. Plus the judge call: ~200 output tokens + ~400 prompt tokens. Total: ~2,600 tokens per scene.
- **Image (per panel):** 2 VLMs × ~200 output tokens + ~1,000 prompt tokens × 2 ≈ ~2,400 tokens per panel.

For a 30-scene chapter, that's ~78,000 text tokens + ~72,000 image tokens ≈ **~150,000 tokens per chapter.** At NIM's token rate (free tier ~30k/min, Build tier ~$0.001/1k output), a heavy user producing 4 chapters/day is at ~600k tokens/day — within the free tier but with no margin, and an error (a runaway retry loop, a token-heavy judge prompt, a 429 storm) can push that 5–10× in minutes.

Three cost-related failure modes are foreseeable:

1. **Runaway retry** — a flaky NIM model returns 502; the orchestrator retries 5×; each retry costs 2,600 tokens. One bad minute can cost a chapter's worth of tokens.
2. **Image-scoring cascade** — the image analyzer runs on every panel, even panels where the script is empty (e.g. a pure action panel with no dialogue). The user didn't ask for image scoring on those; we run it anyway because the flag is on.
3. **Compounding per call** — the judge model is a third NIM call per scene. If a user runs 5 chapters in parallel (5 background runs from the SPA), the daily cap is reached by chapter 3.

The current code has **no cost guard at all.** The `nim_llm_model` is hardcoded; every call goes through with the prompt we built; the cost is whatever NVIDIA charges. A cost overrun is the user's problem, surfaced only as a credit-card bill.

We need cost guardrails **before** the decision layer lands, because the decision layer is what makes overrun easy.

---

## 2. Decision

We adopt a **defense-in-depth** cost model: a daily cap as the last line of defense, per-run and per-scene caps as the day-to-day control, and retry/backoff discipline as the first line.

### 2.1 Four-tier token cap, each tier independently configurable

- **Per-call cap** (default 4,000 output tokens) — hard limit on a single NIM response. The decision layer truncates the response with a warning if the cap is hit; the truncation is recorded in `decision_log.jsonl` as `"truncated": true`.
- **Per-scene cap** (default 6,000 tokens; image: default 4,000 tokens) — sum of all NIM calls contributing to a single scene decision (text or image). Exceeding the per-scene cap raises `SceneBudgetExceeded`; the scene is **marked needs-review** and falls back to the single-model baseline path.
- **Per-run cap** (default 100,000 tokens) — sum of all NIM calls for one orchestrator run. Exceeding the per-run cap raises `RunBudgetExceeded`; the run is **paused** (not killed) and a HITL dialog is surfaced: "Resume with bigger cap / Use single-model baseline / Cancel."
- **Per-day cap** (default 200,000 tokens) — sum of all NIM calls in a UTC day across all runs. Exceeding the per-day cap raises `DailyBudgetExceeded`; all new NIM decision calls in the day **fall back to the single-model baseline** (PLAN-002 §4) and a banner is shown in the SPA: "Daily cap reached — using fallback model."

All four caps are **per-tier** in the sense that a per-run overrun does not block a different run in the same day; a per-day overrun blocks all new decision calls regardless of run. The hierarchy is: per-call (always on) ⊂ per-scene ⊂ per-run ⊂ per-day.

All four caps are **configurable** in `config/settings.json` under `nim.decision_*`. Defaults above are the proposed values; users can raise or lower.

### 2.2 Single-model fallback is always available

- The decision layer ships with a **fallback to the single-model baseline path** (the existing `agent2_scriptwriter.py` tool-use loop, refactored to use a single NIM call with a content-fidelity prompt suffix). This is the path the orchestrator took before D4.
- The fallback path is the **only path that runs when `nim.decision_enabled=false`** in config (D4's kill switch).
- The fallback path is **also** the path that runs when the daily cap is hit.
- The fallback path is **also** the path that runs when the NIM API returns 429 for >30 seconds (backoff exhausted). See §2.4.
- The fallback path emits a `decision_log.jsonl` record with `"fallback_reason": "daily_cap | kill_switch | rate_limit | run_budget_exceeded | scene_budget_exceeded"` so the audit chain records *why* the fallback ran.

### 2.3 Cost attribution is per-chapter, surfaced in the SPA

- Every NIM call records its tokens to `decision_log.jsonl` with `"chapter_id"`, `"project_id"`, `"scene_id"` (or `"panel_id"` for image calls), and `"run_id"`.
- The `StateStore` (PLAN-003) aggregates tokens per chapter at `chapter.token_usage.{text,image,total}` and per project at `project.token_usage.{today,this_week,this_month}`.
- The SPA surfaces a **cost panel** in the editor toolbar (right of the run-status pill): "12,450 / 200,000 tokens today · Chapter 7: 1,840 tokens." Clicking opens a per-chapter breakdown: scene list with per-scene token cost.
- A **budget gauge** in the project dashboard shows the same data as a percentage bar.

### 2.4 Backoff and circuit-breaker on 429 / 5xx

- On `429 Too Many Requests` or `5xx Server Error`, the decision layer backs off with exponential jitter: 1s, 2s, 4s, 8s, 16s, then a hard cap of 30s.
- After **3 consecutive retries with the same model**, the decision layer swaps to the fallback model (the next model in `nim.decision_fallback_models` config; defaults to the same model class, lower variant).
- After **3 consecutive swaps** (i.e. 9 total retries across 3 models), the decision layer gives up, falls back to the single-model baseline, and records `"fallback_reason": "exhausted_retries"` in the decision log.
- A **circuit breaker** opens for 5 minutes after any 3-retry-with-swap pattern; during open state, new NIM calls go straight to the fallback model without trying the primary. The breaker closes after 5 minutes of no errors.

### 2.5 Image scoring is opt-in per call site, not global

- The image analyzer (`nim_decision.decide_image`) is called from **two places**: `agent1_extractor.py` (best-panel selection) and a future `agent5_compiler.py` use case. The call site must opt in with a `purpose` argument: `decide_image(task="best_panel", candidates=[...], purpose="panel_selection")`.
- A per-purpose budget tracks tokens separately. Default per-purpose daily caps:
  - `panel_selection`: 50,000 tokens/day
  - `panel_validation`: 20,000 tokens/day
  - other purposes: 10,000 tokens/day each
- When a purpose's daily cap is hit, the call site **skips the image call** and uses the heuristic baseline (e.g. largest crop, first crop). The skip is recorded in the decision log with `"fallback_reason": "purpose_cap_reached"`.

### 2.6 Runaway-retry guard

- A **session-level token meter** in `nim_decision_singleton()` records tokens per session (per orchestrator process). If the per-run cap is exceeded, the meter raises immediately; the orchestrator catches it, pauses the run, and surfaces the HITL dialog.
- A **velocity check** detects "tokens consumed in the last 60 seconds." If velocity exceeds 5,000 tokens/minute, the meter rate-limits subsequent calls to 50/second. This is the last-line defense against a token-bomb retry loop.

### 2.7 Budgets are visible before they bite

- The SPA's **project dashboard** shows a 7-day rolling token-usage chart (Nivo or Visx) sourced from `decision_log.jsonl` aggregations.
- A **"dry-run" mode** is added to the decision layer: `nim.decision_dry_run=true` causes every NIM call to be logged but not actually made; the orchestrator continues with the fallback path. This lets users preview the cost of a chapter without spending tokens. The dry-run record is marked `"dry_run": true` in the decision log and excluded from the per-day cap (it's zero tokens).
- A **"preview budget" panel** in the editor estimates the token cost of a chapter before it runs, based on the number of scenes and the chapter's prior average scene cost. This is a forecast, not a guarantee.

### 2.8 The NIM API key is the only thing that makes overrun expensive; the rest is engineering

- The NIM key is rotated (CRIT-1 from the audit) and moved to `.env`. The key is loaded once at boot and never logged.
- A **"soft kill"** config option `nim.decision_soft_kill=true` causes new NIM calls to be no-op'd and routed to the fallback path, but keeps the decision layer alive (so the rest of the orchestrator can run). This is the right setting for users who want to conserve credits but still ship a chapter.

---

## 3. Why these choices

### 3.1 Why a four-tier cap

- A **single global cap** (e.g. just the daily cap) is what every codebase starts with. The regret shows up the first time a user wants to run a single big chapter without affecting other users' budgets. The per-run and per-scene caps are the granularity that makes multi-user and multi-run safe.
- The **per-call cap** is the only one that's always on; it's a safety net against a single misconfigured prompt (e.g. a 20k-token system prompt) that doesn't reach the per-scene or per-run tier.
- The hierarchy is **monotonic** in the sense that the per-day cap is the most generous and the per-call cap is the tightest. A user who wants only one cap can set the others to infinity.

### 3.2 Why fallback to a single-model baseline, not a smaller model

- The fallback path is **what the orchestrator ran before D4.** It works. It costs less. It doesn't have ensemble quality, but it doesn't have ensemble cost either.
- A "smaller model" fallback (e.g. 8B vs 70B) sounds cheaper but introduces a quality cliff: the script suddenly sounds different. The single-model baseline is the same model the user has been hearing all along, just with a content-fidelity prompt suffix.
- The fallback path is **always tested** because it's the path the orchestrator takes in tests. We don't need a separate test suite for the fallback; the existing `verify_manhwa_pipeline.py` covers it.

### 3.3 Why per-purpose image budgets

- The image analyzer is the most expensive call in the system (~2,400 tokens per panel × 30 panels = ~72,000 tokens per chapter). Uncontrolled, it's 1/3 of the daily budget for one chapter.
- The `panel_selection` use case is the most valuable — it picks the best of multiple OCR'd crops. Without it, the user is stuck with whatever the cropper returns, which is often a half-page with two panels.
- The `panel_validation` use case is **less** valuable — it double-checks the selection. We can run it less often (default cap 20,000) without losing much.
- A per-purpose budget lets the user say "I want to spend on selection, not on validation." This is the same trade-off as "I want to spend on TTS, not on BGM licensing."

### 3.4 Why circuit-breaker and rate-limit velocity, not just the caps

- The caps are **after-the-fact.** A cap that's hit at the 4th chapter doesn't help the user who's already been charged for chapters 1–3.
- The circuit breaker is **proactive.** It says "this NIM endpoint is flaky right now, don't keep hammering it." The 5-minute window is long enough to ride out a NIM incident, short enough that a temporary blip doesn't lock the user out for a day.
- The velocity check is the **last line.** It's the answer to "what if a bug in the retry loop causes 100,000 tokens in 60 seconds?" The 5,000 tokens/minute cap is well above any legitimate use case; only a runaway loop exceeds it.

### 3.5 Why a dry-run mode

- The user's first experience with the decision layer should not be a surprise $5 bill. Dry-run lets them preview the cost.
- Dry-run is also a debugging tool: it shows the prompts, the candidates, the judge's reasoning, all without spending tokens. A user who's not sure why the ensemble picked one candidate over another can re-run in dry-run and see.
- Dry-run is excluded from the per-day cap because it's zero tokens. This means a user can leave dry-run on indefinitely without affecting the budget.

### 3.6 Why token attribution is per-chapter, not per-scene

- A user looking at the cost panel wants to answer "which chapter is expensive?" Per-scene attribution is one level deeper; it's there for the "drill in" view but the headline number is per-chapter.
- The per-scene data is in the decision log anyway; the per-chapter aggregation is a simple `groupby(chapter_id).sum(tokens)`. We don't lose data; we just present it at the right granularity.
- Per-chapter attribution also makes **budget alerts** meaningful: "Chapter 7 is at 80% of the per-chapter cap" is actionable. "Scene 14 is at 80% of the per-scene cap" is not.

### 3.7 Why the NIM key rotation is a part of this ADR

- Cost overrun is the **only** operational risk that the NIM key rotation addresses. A leaked key is a cost-attribution problem, not a security problem in this codebase (the data isn't sensitive, but the bill is).
- This ADR is the right home for the rotation, even though it's also a CRIT-1 audit follow-up, because the rotation is **motivated by cost.** Security is a side-effect, not the goal.

---

## 4. Consequences

### 4.1 Positive

- **Cost overruns are bounded** at four independent tiers. A user who's surprised by a bill has the budget gauge and the dry-run mode to answer "how did this happen?" The answer is always in `decision_log.jsonl`.
- **Multi-user and multi-run are safe.** Per-run caps prevent one runaway run from eating the day's budget. Per-purpose caps prevent one image-analysis use case from starving another.
- **The fallback path is well-trodden.** It's the path the orchestrator took before D4. It's covered by the existing test suite. There's no "new code path that might be buggy" risk.
- **Dry-run is a debugging and preview tool** that costs nothing to run.
- **The circuit breaker and velocity check are the answers to "what if NIM goes down at 3am?"** The user wakes up to a 5-minute blip, not a 12-hour outage.

### 4.2 Negative / costs

- **Four tiers of cap is more to configure** than one. A user who only cares about the daily cap can ignore the other three; a user who wants fine-grained control gets it. The cost is the four config keys.
- **Per-purpose image budgets** are another thing to track. The default values are sensible, but a user who adds a third purpose has to think about a cap for it.
- **The fallback path's quality cliff** — if a user enables D4 and then disables it (or hits a cap), the script suddenly sounds different. This is the right trade-off (continuity over quality during outages) but it should be visible in the SPA.
- **The velocity check's 5,000 tokens/minute threshold** is a guess. A future test might show legitimate use cases exceed it. The threshold is configurable.
- **Dry-run mode is not the same as running for real.** A user who previews in dry-run and then runs for real may see a different cost (because dry-run doesn't include the judge call's full reasoning, or because the candidates differ slightly). The forecast is a forecast, not a guarantee.

### 4.3 Neutral

- The NIM key rotation is a one-time setup task; the .env convention is well-understood.
- The cost panel is one more component in the SPA. The data is already in the decision log; the panel is a thin read on top of it.
- The circuit breaker is a small piece of stateful code; it's tested in isolation.

---

## 5. Implementation

### 5.1 Files to create

| File | Purpose | LOC |
|---|---|---|
| `agents/nim_costs.py` | `TokenMeter` class with per-call / per-scene / per-run / per-purpose / per-day meters, velocity check, circuit breaker. | ~350 |
| `agents/nim_fallback.py` | Wraps the single-model baseline path (`agent2_scriptwriter.py`'s pre-D4 tool-use loop) behind the same interface as the decision layer. | ~150 |
| `tools/cost_dashboard.py` | CLI: `python tools/cost_dashboard.py --project <id> --period 7d` prints a token-usage breakdown. | ~120 |
| `web/src/components/cost/CostPanel.tsx` | The SPA cost panel: per-chapter + per-day gauge. | ~180 |
| `web/src/components/cost/BudgetAlert.tsx` | Toast when a cap is hit; banner when daily cap is reached. | ~120 |
| `tests/nim/test_token_meter.py` | Tests for the four-tier meter. | ~200 |
| `tests/nim/test_circuit_breaker.py` | Tests for the circuit breaker state machine. | ~150 |
| `tests/nim/test_fallback_path.py` | Tests for the single-model fallback wrapper. | ~120 |
| `tests/nim/test_dry_run.py` | Tests for the dry-run mode (zero tokens, no actual NIM calls). | ~80 |

### 5.2 Files to modify

| File | Change |
|---|---|
| `agents/nim_decision.py` | Add per-call / per-scene / per-purpose cap checks before every NIM call. Add dry-run flag. Emit `"fallback_reason"` in decision log when fallback is used. |
| `agents/agent2_scriptwriter.py` | Catch `SceneBudgetExceeded`, `RunBudgetExceeded`, `DailyBudgetExceeded`; mark scene `needs_review` and route to fallback. |
| `agents/agent1_extractor.py` | Catch `PurposeCapReached`; skip image call and use heuristic. |
| `agents/orchestrator.py` | Catch `RunBudgetExceeded`; pause the run and surface HITL dialog. |
| `config/settings.json` | Add `nim.decision_dry_run`, `nim.decision_soft_kill`, `nim.cost.{per_call,per_scene,per_run,per_day}_cap`, `nim.cost.purpose_caps.{panel_selection,panel_validation,default}`, `nim.cost.velocity_cap_per_minute`, `nim.cost.circuit_breaker_open_seconds`. |
| `web/src/lib/api.ts` | Add a `useCostUsage(projectId)` hook. |
| `web/src/app/editor/[projectId]/[chapterId]/page.tsx` | Add the CostPanel next to the run-status pill. |
| `verify_manhwa_pipeline.py` | Add G5 (cost guard) — a test that asserts the meter halts the run at the per-run cap. |

### 5.3 Verification

| Check | How |
|---|---|
| Per-call cap | `tests/nim/test_token_meter.py::test_per_call_cap_truncates`. |
| Per-scene cap | `tests/nim/test_token_meter.py::test_per_scene_cap_marks_needs_review`. |
| Per-run cap | `tests/nim/test_token_meter.py::test_per_run_cap_pauses_run`. |
| Per-day cap | `tests/nim/test_token_meter.py::test_per_day_cap_routes_to_fallback`. |
| Per-purpose image cap | `tests/nim/test_token_meter.py::test_purpose_cap_skips_image`. |
| Velocity check | `tests/nim/test_token_meter.py::test_velocity_check_rate_limits`. |
| Circuit breaker | `tests/nim/test_circuit_breaker.py::test_breaker_opens_after_3_swaps` and `::test_breaker_closes_after_5_minutes`. |
| Fallback path | `tests/nim/test_fallback_path.py::test_fallback_records_reason`. |
| Dry-run | `tests/nim/test_dry_run.py::test_dry_run_zero_tokens`. |
| Cost panel | `web/src/tests/cost-panel.test.tsx` — asserts the panel renders the per-day gauge and the per-chapter breakdown. |
| Budget alert | `web/src/tests/budget-alert.test.tsx` — asserts the banner is shown when daily cap is reached. |
| G5 stage gate | `verify_manhwa_pipeline.py::test_g5_cost_guard` — sets `nim.cost.per_run_cap=1000`; runs a chapter; asserts the run pauses and surfaces the HITL dialog. |

### 5.4 Rollout

1. Land `agents/nim_costs.py` with the four-tier meter, velocity check, and circuit breaker.
2. Land `agents/nim_fallback.py` wrapping the existing single-model baseline.
3. Wire `agents/nim_decision.py` to the meter; add per-call and per-scene cap checks.
4. Wire `agent2_scriptwriter.py` to catch cap exceptions; route to fallback.
5. Land the per-purpose image budgets in `agent1_extractor.py`.
6. Land the per-run cap pause + HITL dialog in `orchestrator.py`.
7. Land the SPA CostPanel + BudgetAlert.
8. Land `tools/cost_dashboard.py`.
9. Land the dry-run mode (`nim.decision_dry_run=true`).
10. Land G5 in `verify_manhwa_pipeline.py`.
11. Land `nim.decision_soft_kill=true` as the kill switch in config.
12. After all checks pass, set `nim.decision_enabled=true` in `config/settings.json` (already the default in PLAN-002).

---

## 6. Open Questions

1. **Per-purpose caps are configurable, but should they be auto-tuned?** — the user might not know how much `panel_validation` should cost. Default: **manual**, with sensible defaults documented in `config/settings.json` and a `tools/cost_dashboard.py` recommendation based on the last 7 days.
2. **Velocity cap of 5,000 tokens/minute** — is this too aggressive for legitimate heavy runs? Default: **5,000**, configurable. The threshold is logged in the decision log when it triggers, so a user can see if it's biting.
3. **Circuit-breaker open duration of 5 minutes** — should it be longer (10, 30 minutes) for users who want less flapping? Default: **5 minutes**, configurable. The duration is in `nim.cost.circuit_breaker_open_seconds`.
4. **Fallback path on rate-limit (429) — should we wait or switch?** — current decision is "switch after 3 retries with backoff." A user might prefer "wait it out." Default: **switch**, because the NIM free tier has per-minute caps that recover in seconds; a hard wait would block the user for the full quota window.
5. **Token attribution to the user (not the project)** — should `decision_log.jsonl` carry a `user_id` field, so a multi-user deployment can attribute cost per user? Default: **no user_id in v1** (single-user); field reserved in the schema for v2.
6. **Soft-kill vs hard-kill semantics** — soft-kill routes to fallback; hard-kill refuses to start a new run. Default: **soft-kill** in v1; **hard-kill** is a future option for users who want to enforce a strict budget.
7. **Per-scene cap of 6,000 tokens** — is this enough for the 8-step tool-use loop's longest step? Default: **6,000**, configurable. The 8-step loop's longest step is ~2,000 output tokens, so 6,000 leaves headroom.
8. **Should the dry-run mode be available in production?** — i.e. should a user with `nim.decision_enabled=true` be able to flip `nim.decision_dry_run=true` from the SPA toolbar? Default: **yes**, with a confirmation dialog ("This will preview the chapter without spending tokens. Real run cost may differ.").

---

## 7. Stage Gates

| Gate | Pass criteria |
|---|---|
| G1 — Per-call cap truncates | `tests/nim/test_token_meter.py::test_per_call_cap_truncates`; a 5,000-token response to a 4,000-cap is truncated and recorded as `"truncated": true`. |
| G2 — Per-scene cap marks needs-review | `tests/nim/test_token_meter.py::test_per_scene_cap_marks_needs_review`; a 7,000-token scene is marked and the fallback path runs. |
| G3 — Per-run cap pauses | `tests/nim/test_token_meter.py::test_per_run_cap_pauses_run`; a 101,000-token run pauses and the HITL dialog is surfaced. |
| G4 — Per-day cap routes to fallback | `tests/nim/test_token_meter.py::test_per_day_cap_routes_to_fallback`; the 201,000th token of the day triggers fallback. |
| G5 — Per-purpose image cap skips | `tests/nim/test_token_meter.py::test_purpose_cap_skips_image`; the 50,001st `panel_selection` token triggers the heuristic. |
| G6 — Velocity check rate-limits | `tests/nim/test_token_meter.py::test_velocity_check_rate_limits`; 5,001 tokens in 60s triggers a 50/sec cap. |
| G7 — Circuit breaker opens | `tests/nim/test_circuit_breaker.py::test_breaker_opens_after_3_swaps`. |
| G8 — Circuit breaker closes | `tests/nim/test_circuit_breaker.py::test_breaker_closes_after_5_minutes`. |
| G9 — Fallback records reason | `tests/nim/test_fallback_path.py::test_fallback_records_reason`; the decision log shows `"fallback_reason"`. |
| G10 — Dry-run zero tokens | `tests/nim/test_dry_run.py::test_dry_run_zero_tokens`; no NIM call is made; the decision log shows `"dry_run": true`. |
| G11 — Cost panel renders | `web/src/tests/cost-panel.test.tsx`. |
| G12 — Budget alert banner | `web/src/tests/budget-alert.test.tsx`. |
| G13 — Cost-guard stage gate | `verify_manhwa_pipeline.py::test_g5_cost_guard`. |

---

## 8. References

- Plan-002 §0, §3, §4, §5, §6, §7 — the NIM decision layer that this ADR guards.
- ADR-001 D4 — the NIM decision authority decision.
- ADR-005 (forthcoming) — observability & decision audit; the cost-telemetry surface.
- ADR-003 — decision log rotation; the data feed for cost attribution.
- Stripe API rate-limit handling — the circuit-breaker + exponential-backoff pattern.
- AWS SDK retry — the jitter pattern in §2.4.
- The "soft kill" pattern from feature-flag systems (LaunchDarkly, Split) — the same idea, applied to a model.
