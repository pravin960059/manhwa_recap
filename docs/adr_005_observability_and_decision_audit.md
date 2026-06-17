# ADR-005: Observability, Decision Audit, and HITL Review Surface

**Date:** 2026-06-07
**Status:** Proposed
**Deciders:** assistant (authored), user (to ratify)
**Supersedes:** none
**Superseded by:** none
**Related:** ADR-001 (D4 — NIM decision authority), PLAN-002 (NIM decision layer), PLAN-003 (state refactor), ADR-003 (decision log is the audit feed), ADR-004 (cost telemetry is one observation surface), PLAN-004 (SPA is the presentation surface)

---

## 1. Context

The Manhwa Video Factory is a multi-agent pipeline. The user delegates a chapter to the orchestrator, the orchestrator fans out to six agents, each agent produces a stage artifact, the artifacts combine into a video, and the user reviews. This is a **multi-hour, multi-decision, multi-file** workflow. The user is not in the loop for most of it.

The audit findings (`docs/code_review_findings.md`) called out three observability gaps:

- **No structured logging.** Every agent logs with `print()` or Python's `logging` module at `INFO` level. A user who wants to know "why did the scriptwriter choose this script for scene 14?" has to grep through stdout, which is not preserved past the run.
- **No decision audit trail.** The NIM decision layer (PLAN-002) will make 30+ decisions per chapter (2 candidates × 15 scenes + 30 image scores). Each decision has a prompt, a response, a judge verdict, and a fallback reason. None of this is recorded today. After a chapter ships, the user can't answer "did the decision layer do what I expected?"
- **No HITL surface.** When the decision layer raises `HitlRequired` (low token overlap, scene budget exceeded, judge disagreed), the orchestrator currently marks the scene `needs_review=true` and moves on. The user has to open the project directory and read the JSON to see the flag. There is no in-app inbox, no badge, no toast, no email.

PLAN-002, ADR-003, and ADR-004 each emit data: the decision log, the state store, the cost meter. None of them say **how that data is surfaced.** This ADR is the answer.

The pipeline is also **content-fidelity-bound** (the locked-in 2026-06-07 rule: the LLM is a rephraser, not an author). Every decision in the pipeline should be auditable against the source OCR text. The audit trail is the *only* mechanism that lets the user answer "did the script drift from the source?"

---

## 2. Decision

We adopt a **four-layer observability model**:

1. **Structured logs** (machine-readable, file-persisted, queryable)
2. **Decision log** (append-only JSONL, the canonical audit feed)
3. **State store** (PLAN-003, the live source of truth for the SPA)
4. **SPA surfaces** (the only thing the user actually looks at)

Each layer has a distinct purpose, lifecycle, and consumer. We do not mix them.

### 2.1 Layer 1 — Structured logs (`stage.log` per run)

- Every agent writes to `workspace/runtime/<run_id>/stage.log` using **structured JSON lines** (one JSON object per line, newline-delimited).
- The schema is fixed:

  ```json
  {
    "ts": "2026-06-07T10:23:45.123Z",
    "level": "INFO",
    "agent": "agent2_scriptwriter",
    "run_id": "run_20260607_102345",
    "project_id": "martial_streamer",
    "chapter_id": "chapter_2",
    "scene_id": "scene_14",
    "event": "decision_made",
    "data": {
      "decision_id": "dec_abc123",
      "winner": "candidate_2",
      "judge_score": 0.82,
      "fallback_reason": null
    }
  }
  ```

- Levels: `DEBUG`, `INFO`, `WARNING`, `ERROR`. `WARNING` is for recoverable anomalies (cap hit, retry succeeded). `ERROR` is for things that affect the output (fallback to baseline path, scene marked needs-review, run paused).
- The `data` field is **open** but the schema for known events is documented in `docs/log_schema.md` (NEW, ~100 LOC). New events are added by appending to the schema, never by changing existing keys.
- Logs are **never deleted** while the run is in `workspace/runtime/`. The state store's `run.finish_run()` moves the run to `workspace/runs_completed/<run_id>/` and gzips `stage.log` there. Retention: **90 days** for completed runs.
- The log is **never re-written.** Append-only. A `tail -F` of the log is the SSE feed for the SPA's live-preview pane (PLAN-004 §3.7).
- The log is **never the source of truth for business state.** The state store is. The log is the *narrative* of what happened, not the *result* of what happened.

### 2.2 Layer 2 — Decision log (`workspace/decision_log.jsonl`, the canonical audit feed)

This is the layer that ADR-003 locked. We extend it here with two new fields and one new behaviour:

- **New field `candidates`:** an array of `{model, prompt_hash, response, tokens_in, tokens_out, latency_ms}` records, one per candidate the decision layer tried. The `response` is the **full** NIM response, not a summary.
- **New field `judge`:** when a judge was used, the full judge record: `{model, prompt, response, verdict, score}`. When a judge was not used, the field is `null`.
- **New event type `decision_log_superseded`:** when a record is corrected, the new record carries `"supersedes": "<old_id>"` and the audit chain is walked. The `walk_chain(id)` API on the StateStore is exposed for the SPA.
- **New behaviour `decision_audit_chain`:** a CLI / API that, given a `scene_id`, walks back from the scene's `derived_from` to its `frame.ocr_text` to its `frame.png_path` to the original PDF page. This is the G7 stage gate from PLAN-003 — the chain is auditable end-to-end.

The decision log is **the** audit feed. The state store references decision_log records by `id` (UUIDv7, ADR-003). The SPA can render the full prompt/response/verdict for any decision by reading the log directly.

### 2.3 Layer 3 — State store (PLAN-003, ADR-003)

The state store is the **live source of truth** for the SPA. It carries:

- `run.status` — `idle | running | paused | completed | failed | cancelled`. The orchestrator transitions this; the SPA subscribes via SSE.
- `run.hitl_queue` — array of `{scene_id, reason, severity, decision_id, raised_at}`. The decision layer pushes here; the SPA shows it as an inbox.
- `chapter.token_usage` (ADR-004) — `{text, image, total, by_scene, by_purpose}`. Updated on every decision.
- `chapter.needs_review_count` — counter. Bumped on every `needs_review=true` scene. Drives the project-dashboard badge.

The state store is the only layer that the SPA can mutate. Everything else is read-only.

### 2.4 Layer 4 — SPA surfaces (the only thing the user actually looks at)

The SPA exposes six surfaces, each tied to a layer:

| Surface | Source | Where | Updated |
|---|---|---|---|
| **Live stage log** | `stage.log` (Layer 1) | Bottom of editor, collapsible | SSE on every line written |
| **Decision inspector** | `decision_log.jsonl` (Layer 2) | Per-scene card, "Show source" expansion | On click, fetches the record by id |
| **HITL inbox** | `run.hitl_queue` (Layer 3) | Top-right toolbar, badge counter | SSE on every push |
| **Run timeline** | `run.events` (Layer 3) | Bottom panel, horizontal scrubber | SSE on every transition |
| **Cost panel** | `chapter.token_usage` (Layer 3 + ADR-004) | Toolbar, gauge + chapter breakdown | Polled every 5s + SSE on chapter end |
| **Audit chain** | `scene.derived_from` → decision_log → frame (Layer 3 + Layer 2) | Per-scene card, "Audit chain" expansion | On click, walks the chain |

Each surface is read-only by default. The HITL inbox is the only surface that accepts writes from the user.

### 2.5 The HITL review surface

This is the most important surface, because it's the one the user *must* look at to ship a chapter.

- **Triggers** — anything that affects the script's faithfulness, the run's progress, or the budget:
  - `decision_layer.low_overlap` — token-overlap Jaccard < 0.30 between candidates (PLAN-002 §4).
  - `decision_layer.judge_disagreement` — judge score < 0.6.
  - `decision_layer.scene_budget_exceeded` — single scene over its cap (ADR-004 §2.1).
  - `decision_layer.fallback_used` — fallback to single-model baseline for any reason.
  - `orchestrator.run_paused` — per-run cap hit (ADR-004 §2.1).
  - `orchestrator.image_purpose_cap` — image scoring skipped for a panel.
  - `content_fidelity.ocr_missing` — empty OCR for a panel (became `[SILENT SCENE]` per content-fidelity rule).
- **Severity** — `info`, `warning`, `block`:
  - `info` — the user is informed but the run continues. Examples: fallback used, image cap hit.
  - `warning` — the user is informed and the scene is marked `needs_review=true`. Examples: low overlap, judge disagreement.
  - `block` — the run is paused and the user must act. Examples: per-run cap hit, missing OCR for a critical panel.
- **Surface in the SPA** — top-right inbox icon with a badge counter. Click opens a side panel listing all `hitl_queue` entries, grouped by `block` / `warning` / `info`. Each entry has:
  - Scene thumbnail (from `frame.png_path`)
  - Decision id (UUIDv7)
  - Reason (human-readable)
  - Action buttons: **Approve** (mark reviewed, dismiss), **Reject with reason** (free-text, raises `decision_log_superseded` with the reason), **Regenerate** (re-run decision with optional prompt override).
  - **Show source** button (always present, opens the audit-chain expansion).
- **Email/Slack fallback** — for `block` severity, the user gets a webhook notification. Webhook URL is `nim.hitl_webhook_url` in config (optional). When unset, no notification is sent. Default: unset.

### 2.6 Live preview via SSE

The SPA's live preview is the editor's most-loved surface. It streams `stage.log` as the run progresses. The implementation:

- `web_server.py` exposes `GET /api/state/<run_id>/stream` (already in PLAN-003 §6) which tails `stage.log` and the state store.
- The SPA opens this SSE on entering the editor. On every new line, the SPA:
  - Parses the JSON.
  - Updates the run-timeline scrubber if `event` is a stage transition.
  - Updates the live-stage-log panel if the event is from the current agent.
  - Bumps the HITL inbox if the event is a HITL trigger.
  - Updates the cost panel if the event is a token-usage record.
- The SSE is **read-only.** The SPA never writes to it.
- The SSE survives run pauses and resumes (the stream stays open; the orchestrator pushes a `paused` event and waits).

### 2.7 Audit chain is a first-class API

The content-fidelity rule (locked 2026-06-07) requires every scene to be auditable against its source. The audit chain is the implementation:

```
scene.script (in video.json v1)
  → scene.derived_from (decision_log.jsonl record id)
    → frame.ocr_text (in page_<id>.frame.json v1)
      → frame.png_path (file path)
        → chapter.pdf_path (in chapter.json v1)
          → project.source_pdf_path (in project.json v1)
```

The chain is **always present** in the state store, by construction. The state-store writers add `derived_from` on every `upsert_video()` that includes a script change. Removing `derived_from` requires explicit `state_store.audit_chain_release()` and is recorded as a `WARNING` in the stage log.

A new SPA surface — **Audit chain** — shows this chain visually as a tree, with each node clickable to show its source content. The "Show source" button (already in PLAN-004 §0 + §3.7) opens this tree.

### 2.8 Audit retention

- **Decision log**: 30 days, daily rotation to `decision_log.<UTC-date>.jsonl.gz` (ADR-003 §2.5).
- **Stage logs**: 90 days per completed run, gzipped in `workspace/runs_completed/`.
- **State store**: indefinite. A chapter is part of the project; a project is part of the workspace; the workspace is the user's data.
- **Audit chain**: same lifetime as the state store. Once a record is in the state store, its chain is walkable forever (even after the decision log rotates out, the chain still resolves to the last-known decision).

---

## 3. Why these choices

### 3.1 Why four layers, not one

- **One layer that does everything** is what every observability stack starts with. The regret shows up when the layer's lifecycle doesn't match the data's lifecycle: structured logs that should rotate daily compete with state that should be permanent.
- The **decision log is the audit feed** because it's append-only, gzipped, and rotated. The state store can't be rotated; the structured logs can't be the audit feed because they're narrative, not data.
- The **SPA surfaces are read-only by default** because the state store is the only authoritative write target. The user acts through the HITL inbox; the orchestrator acts through the state store; the SPA renders.
- **Each layer has a distinct retention policy** (90 days for stage logs, 30 days for decision log, indefinite for state). This matches how the user actually uses the data: stage logs for post-mortem, decision log for compliance, state store for the chapter they're working on now.

### 3.2 Why structured JSON logs, not free-form

- **Free-form logs are grep-friendly but not queryable.** A user who wants "every fallback to single-model baseline" today has to grep for the string "fallback"; a structured log lets them query by `data.fallback_reason`.
- **JSON is the lingua franca of modern observability** (Loki, Datadog, OpenSearch). If the user later wants to ship stage logs to a third-party tool, the format is ready.
- **The fixed schema prevents "every agent logs differently" fragmentation.** The `event` field is a known set; the `data` field is open but documented. New events are added by appending to `docs/log_schema.md`, never by changing existing keys.

### 3.3 Why the HITL inbox is in the SPA, not email

- **Email is a one-way channel.** The user gets a notification, opens the email, and is now outside the app. They click a link, the link opens the SPA, the SPA shows the scene — but the email can't carry the scene's source frame, the audit chain, or the per-candidate comparison. Email is a *pointer*, not a *surface*.
- **The SPA inbox has the full context** — scene thumbnail, candidates, judge verdict, audit chain. The user can act on it without leaving the app.
- **The webhook fallback is for `block`-severity items** — when the run is paused, the user should know *now*, not next time they open the SPA. The webhook is the alarm, the inbox is the dashboard.
- **The badge counter is a small but high-value detail.** "You have 3 needs-review items" is the kind of signal that keeps the user in the loop. A flat list of 30 scenes with no badge is the kind of signal that makes the user stop looking.

### 3.4 Why audit retention is asymmetric

- **Decision logs (30 days) are compliance-grade.** A user who's worried about a specific decision can find it; a user who wants 5 years of decisions has a different problem (legal discovery) that this codebase doesn't solve.
- **Stage logs (90 days) are post-mortem-grade.** "Why did the chapter fail on Tuesday?" is answerable; "Why did the chapter fail in March?" is not, and shouldn't be.
- **State store (indefinite) is the user's data.** A chapter is part of the project; a project is part of the workspace. The user owns it. We don't rotate user data.
- **Audit chain (indefinite) survives rotation** because the chain is materialized in the state store, not reconstructed from the decision log. Even if the decision log rotates out, the chain still walks to the last-known decision.

### 3.5 Why the audit chain is a tree, not a list

- **A scene is a node, not an event.** It has its own state, its own script, its own derived_from. The tree makes this clear: each node is a state, each edge is a derivation.
- **The chain is reconstructable** from any node. The user clicks a scene, sees its source, sees the decisions that produced it, sees the frames those decisions were based on. Click any node, walk the chain.
- **The chain is the content-fidelity enforcement mechanism.** A user who suspects the script drifted can click "Audit chain" and see the OCR text, the candidates, the judge verdict, and the winner — and decide for themselves whether the script matches the source. This is the only way to make a rephrasing LLM auditable.

### 3.6 Why email/Slack webhook is a fallback, not the default

- **Default to in-app.** The user opens the SPA, sees the inbox, acts on it. No email.
- **Webhook on `block` severity.** When the run is paused, the user *must* know. Email is the right channel for "your run is stuck, come back."
- **The webhook is optional, configured by the user.** Default: unset. A user who doesn't want email notifications has a quiet inbox.
- **The webhook is a *pointer*, not a *surface*.** The webhook payload is `{run_id, scene_id, reason, link}` — clicking the link opens the SPA. The user doesn't act on the email; the email tells them to come back.

### 3.7 Why the SPA surfaces are read-only

- **The state store is the single source of truth.** The SPA is a renderer; it doesn't own the data. This means a user can't accidentally fork the state by editing the SPA.
- **The HITL inbox is the only write surface.** The user acts through the inbox; the orchestrator acts through the state store. There's no "edit scene script directly in the SPA" path; there's "approve, reject-with-reason, or regenerate" paths.
- **Read-only SPA means the SPA can be replaced without data loss.** A new UI that talks to the same state store is a future option. A new UI that talks to a different state store is two products. We want the former.

---

## 4. Consequences

### 4.1 Positive

- **Every decision is auditable.** A user who wants to know "why did the scriptwriter pick this for scene 14?" clicks the scene, sees the candidates, sees the judge verdict, sees the source OCR. The answer is one click away.
- **HITL is visible.** A user who's been running a chapter in the background knows when the run is paused, when a scene is flagged, when the budget is hit. The badge counter is the early-warning system.
- **The audit chain is the content-fidelity enforcement mechanism.** The 2026-06-07 rule says the LLM is a rephraser; the audit chain is the *proof* that it is. A user can verify, scene by scene, that the script matches the source.
- **Retention is asymmetric and appropriate.** Stage logs rotate, decision logs rotate, state is permanent. The user doesn't pay for data they don't need; the data they need is permanent.
- **The SPA is replaceable.** A new UI that talks to the same state store is a future option. A new UI that talks to a different state store is two products.

### 4.2 Negative / costs

- **Four layers is more to maintain** than one. The state store, the decision log, the stage log, and the SPA surfaces each have their own schema, retention, and consumer. A user who only wants to ship a chapter has to know they exist.
- **Structured logging is verbose.** Every log line is a JSON object; a chapter that runs for 10 minutes might emit 50,000 log lines. The 90-day retention means a long-running user accumulates ~5 GB of stage logs.
- **The audit chain is a tree, not a list** — this is more expensive to render in the SPA. A scene's chain can be 5–6 nodes deep; rendering all of them on every scene card is wasteful. The chain is rendered on demand (click "Audit chain"), not eagerly.
- **The HITL inbox is one more thing to triage.** A user who runs 5 chapters a day will see 30+ inbox items. The badge counter helps, but the inbox is the user's responsibility.
- **Webhook is optional, which means a user who doesn't set it can miss a paused run.** The default is "no webhook"; the user has to opt in. The SPA banner on entry ("Your run is paused — open the editor to review") is the in-app mitigation.

### 4.3 Neutral

- **The decision log's `candidates` and `judge` fields are larger than before.** A 30-scene chapter with 2 candidates + 1 judge per scene is ~90 records; with the new fields, each record is ~2 KB. The chapter's decision log is ~180 KB. This is fine.
- **The state store's `run.hitl_queue` is a new top-level field.** It carries an array, not a pointer to the decision log. This is a deliberate choice: the inbox is a *projection* of the decision log, materialized in the state store for fast SPA reads.
- **The audit chain is a tree, but the SPA renders it as a flat list with indentation.** The tree structure is in the data; the rendering is a UX choice. A user who wants the tree can click each node.

---

## 5. Implementation

### 5.1 Files to create

| File | Purpose | LOC |
|---|---|---|
| `agents/observability.py` | `StructuredLogger` class with JSON-line output, level filtering, schema validation, and `event()`/`data()` helpers. | ~250 |
| `agents/hitl.py` | `HitlQueue` class with `push()`, `dismiss()`, `regenerate()`, and the severity classification. | ~200 |
| `web/server/hitl_routes.py` | New REST endpoints: `POST /api/hitl/<run_id>/dismiss`, `POST /api/hitl/<run_id>/regenerate`, `POST /api/hitl/<run_id>/reject`. | ~150 |
| `web/src/components/observability/StageLog.tsx` | Collapsible bottom panel with the live stage log. | ~180 |
| `web/src/components/observability/DecisionInspector.tsx` | Per-scene card expansion showing the full decision record. | ~220 |
| `web/src/components/observability/HitlInbox.tsx` | Top-right inbox with badge counter, severity grouping, action buttons. | ~280 |
| `web/src/components/observability/AuditChain.tsx` | Per-scene card expansion showing the audit-chain tree. | ~200 |
| `web/src/components/observability/RunTimeline.tsx` | Bottom horizontal scrubber showing stage transitions. | ~150 |
| `web/src/components/observability/CostPanel.tsx` | Per ADR-004 §5.1. | ~180 |
| `web/src/components/observability/BudgetAlert.tsx` | Per ADR-004 §5.1. | ~120 |
| `docs/log_schema.md` | Schema reference for `stage.log` events. | ~100 |
| `tools/audit_chain_walker.py` | CLI: `python tools/audit_chain_walker.py --scene <id>` prints the chain as a tree. | ~80 |
| `tests/observability/test_structured_logger.py` | Tests for `StructuredLogger`. | ~150 |
| `tests/observability/test_hitl_queue.py` | Tests for the HITL queue. | ~200 |
| `tests/observability/test_audit_chain.py` | Tests for the audit chain walker. | ~120 |
| `tests/observability/test_sse_stream.py` | Tests for the SSE `/api/state/<run_id>/stream` endpoint. | ~150 |
| `web/src/tests/stage-log.test.tsx` | Renders a sample stage log, asserts the panel updates on SSE push. | ~120 |
| `web/src/tests/hitl-inbox.test.tsx` | Renders a sample HITL queue, asserts the action buttons work. | ~200 |
| `web/src/tests/decision-inspector.test.tsx` | Renders a sample decision record, asserts the candidates and judge are shown. | ~150 |
| `web/src/tests/audit-chain.test.tsx` | Renders a sample audit chain, asserts the tree is walkable. | ~150 |

### 5.2 Files to modify

| File | Change |
|---|---|
| `agents/agent1_extractor.py` | Replace `print()` / `logging.info()` with `StructuredLogger`. Emit `panel_extracted`, `panel_scored`, `image_purpose_cap_hit` events. |
| `agents/agent2_scriptwriter.py` | Same; emit `decision_made`, `decision_fallback`, `scene_needs_review`, `hitl_low_overlap`, `hitl_judge_disagreement`. |
| `agents/agent3_voice.py` | Same; emit `voice_synthesized`, `voice_failed`. |
| `agents/agent4_subtitles.py` | Same; emit `subtitles_generated`, `subtitles_failed`. |
| `agents/agent5_compiler.py` | Same; emit `video_compiled`, `video_failed`, `filter_chain_built`. |
| `agents/orchestrator.py` | Same; emit `run_started`, `run_paused`, `run_completed`, `run_failed`, `hitl_run_paused`, `stage_transition`. Tail `stage.log` to feed SSE. |
| `agents/nim_decision.py` | Add `candidates` and `judge` fields to the decision log records (per §2.2). |
| `agents/state.py` (PLAN-003) | Add `run.hitl_queue` projection; bump `chapter.needs_review_count` on every `needs_review=true` scene. |
| `web_server.py` | Add `/api/hitl/<run_id>/dismiss|regenerate|reject` REST endpoints. Tail `stage.log` for SSE. |
| `config/settings.json` | Add `nim.hitl_webhook_url` (default null), `observability.log_level` (default `INFO`), `observability.log_retention_days` (default 90), `observability.decision_log_retention_days` (default 30). |
| `verify_manhwa_pipeline.py` | Add G14 — observability stage gate (asserts every agent writes structured logs and the audit chain is walkable). |

### 5.3 Verification

| Check | How |
|---|---|
| Structured logger | `tests/observability/test_structured_logger.py` — asserts JSON-line format, level filtering, schema validation. |
| HITL queue | `tests/observability/test_hitl_queue.py` — asserts push/dismiss/regenerate, severity classification. |
| Audit chain | `tests/observability/test_audit_chain.py` — asserts the chain walks end-to-end. |
| SSE stream | `tests/observability/test_sse_stream.py` — asserts the SSE endpoint tails `stage.log` and emits events. |
| Stage log rendering | `web/src/tests/stage-log.test.tsx` — asserts the panel updates on SSE push. |
| HITL inbox rendering | `web/src/tests/hitl-inbox.test.tsx` — asserts the action buttons work. |
| Decision inspector | `web/src/tests/decision-inspector.test.tsx` — asserts candidates and judge are shown. |
| Audit chain rendering | `web/src/tests/audit-chain.test.tsx` — asserts the tree is walkable. |
| G14 stage gate | `verify_manhwa_pipeline.py::test_g14_observability` — runs a chapter, asserts every agent emitted structured logs and the audit chain is walkable. |

### 5.4 Rollout

1. Land `agents/observability.py` with `StructuredLogger`.
2. Land `agents/hitl.py` with `HitlQueue`.
3. Wire all six agents to `StructuredLogger` (replace `print()` and `logging.info()`).
4. Add `run.hitl_queue` projection to `agents/state.py`.
5. Land the SSE tailing in `web_server.py` (`/api/state/<run_id>/stream`).
6. Land `web/server/hitl_routes.py` REST endpoints.
7. Land the SPA surfaces: `StageLog`, `RunTimeline`, `HitlInbox`, `DecisionInspector`, `AuditChain`, `CostPanel`, `BudgetAlert`.
8. Land `tools/audit_chain_walker.py`.
9. Land `docs/log_schema.md` with the known event types.
10. Land G14 in `verify_manhwa_pipeline.py`.
11. Land the optional webhook (`nim.hitl_webhook_url`).
12. After all checks pass, document the observability model in `docs/observability.md` (NEW, ~80 LOC).

---

## 6. Open Questions

1. **Stage log rotation: 90 days vs forever?** — current decision is 90 days. A user who wants longer can set `observability.log_retention_days`. The 5 GB accumulation is a real cost; forever is not free. Default: **90 days**.
2. **Webhook format: Slack-compatible, generic JSON, or both?** — current decision is **generic JSON**, with Slack as a documented example. A user who wants Slack formatting can wrap the generic payload. The webhook is a *pointer*, not a *surface*.
3. **HITL inbox grouping by severity or by chapter?** — current decision is **by severity** (block / warning / info). Grouping by chapter is a future option; severity is the right default because the user acts on severity, not chapter.
4. **Audit chain rendering: tree vs flat list?** — current decision is **flat list with indentation**. The tree is in the data; the rendering is a UX choice. Tree rendering is a future option.
5. **Decision log field size limits** — the new `candidates` and `judge` fields are larger than the old records. Should we truncate the `response` to a max length? Default: **no truncation**, but `observability.max_decision_record_kb` is configurable (default 8 KB) with a `WARNING` if exceeded.
6. **HITL `regenerate` semantics** — does the regenerated scene re-run the full decision layer, or just the judge? Default: **full re-run**, because the user is asking for a different answer, not a different verdict.
7. **The `info`-severity inbox items** — should they appear at all? A user who runs a chapter with 30 fallback scenes will see 30 `info` items. Default: **yes, but in a collapsed group** ("30 fallback scenes — click to expand"). A user can dismiss them all with one click.
8. **Audit chain's `state_store.audit_chain_release()`** — when should this be allowed? Default: **never** in v1. A user who wants to drop the chain is a v2 concern; v1 preserves it always.

---

## 7. Stage Gates

| Gate | Pass criteria |
|---|---|
| G1 — Structured logs | `tests/observability/test_structured_logger.py` — every event in `docs/log_schema.md` is parseable as JSON, has the required fields, and is queryable by `event` and `data.*`. |
| G2 — Decision log fields | `tests/observability/test_decision_log.py` (NEW) — the `candidates` and `judge` fields are present on every record where they apply. |
| G3 — Audit chain walks | `tests/observability/test_audit_chain.py` — the chain walks from `scene.script` to `project.source_pdf_path` for every scene. |
| G4 — HITL queue classifies | `tests/observability/test_hitl_queue.py` — every trigger in §2.5 maps to the right severity. |
| G5 — HITL inbox renders | `web/src/tests/hitl-inbox.test.tsx` — every severity group is rendered with the right action buttons. |
| G6 — Decision inspector renders | `web/src/tests/decision-inspector.test.tsx` — every candidate and the judge (when present) are shown with the right fields. |
| G7 — Audit chain renders | `web/src/tests/audit-chain.test.tsx` — the chain is walkable in the SPA. |
| G8 — SSE stream tails | `tests/observability/test_sse_stream.py` — every new line in `stage.log` is delivered to the SSE within 1 second. |
| G9 — Stage log renders | `web/src/tests/stage-log.test.tsx` — the panel updates on SSE push. |
| G10 — Webhook fires | `tests/observability/test_webhook.py` (NEW) — a `block`-severity HITL push triggers the webhook (with `respx`-mocked HTTP). |
| G11 — Retention enforced | `tests/observability/test_retention.py` (NEW) — stage logs older than 90 days are gzipped/moved; decision log rotates daily. |
| G12 — Content-fidelity audit | `verify_manhwa_pipeline.py::test_g14_observability` — runs a chapter, asserts the audit chain is walkable end-to-end and the script matches the source OCR (G4 from PLAN-002 + G7 from PLAN-003 + G14 from this ADR). |

---

## 8. References

- ADR-001 D4 — the NIM decision authority.
- PLAN-002 — the NIM decision layer; this ADR is the *observation* surface for it.
- PLAN-003 — the state store; this ADR is the *consumer* of `run.hitl_queue` and the audit chain.
- ADR-003 — the decision log; this ADR adds the `candidates` and `judge` fields.
- ADR-004 — the cost guardrails; this ADR is the cost-telemetry surface.
- PLAN-004 — the SPA architecture; this ADR specifies the six observability surfaces.
- OpenTelemetry Logs Data Model — the structured-logging schema reference.
- Loki label conventions — the `event` field naming.
- The "show your work" pattern from modern AI products (Claude's source citations, Perplexity's citations) — the audit chain is the same idea, applied to a rephrasing LLM.
