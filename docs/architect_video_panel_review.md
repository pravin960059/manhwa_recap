# ADR-001: Video Panel, Project/Frame Flow, and UI/UX Architecture

**Status:** Proposed — 2026-06-07
**Supersedes:** none
**Related:** `docs/code_review_findings.md` (audit, 2026-06-06), `docs/plan_video_panel_blur.md` (panel filter chain, 2026-06-07)

---

## 1. Context

The Manhwa Video Factory is a 6-agent pipeline (scraper → extractor → scriptwriter → voice → subtitles → compiler) that turns manhwa panels into YouTube videos. The audit (`code_review_findings.md`) flagged the panel video as visually weak (HIGH-6, MED-11/12), the project/frame management flow as racy and inconsistent (CRIT-3, MED-1/8), and the web UI as a flat HTML form with placeholder text and no icon system (LOW-7, MED-2, plus the whole "two UIs" smell LOW-9).

The user direction (2026-06-07):
- Panel video = **image only, no text, with a blurred background** (planner plan written).
- Project / video / frame management = **fix the flow and remove mismatched/unused elements**.
- UI/UX = **video-editor paradigm**: timeline (Premiere-like), content panel on the right, **proper icons (no emoji/placeholders)**.
- Automation = **multi-model NIM decision authority** (collect → pick best → ensemble vote).
- Content rule (locked): **script, narration, and on-screen text are rephrasings of OCR'd panel text — never invented**.

This ADR scopes the broader redesign, hands off the panel-filter chain to the planner plan, and reserves a follow-up ADR for the UI/UX and NIM decision authority.

---

## 2. Decisions

### D1. Panel video product = blurred-bg + sharp-fg + voice + BGM, no burned text
Hand-off: `docs/plan_video_panel_blur.md`. This ADR ratifies the product spec; the plan ratifies the implementation.

### D2. Project/Video/Frame flow reorganisation
Three concepts, one source of truth, no duplication:

| Concept | Persisted as | Owns |
|---|---|---|
| **Project** | `workspace/projects/<sanitized>/project.json` | Title, author, genre, chapter list, cover image, last-edited timestamp. |
| **Video** | `workspace/projects/<sanitized>/videos/<video_id>/video.json` | Per-video pipeline run, script, voice, subtitles, compiled MP4, status. A project has N videos (one per chapter, optionally shorts). |
| **Frame** | `workspace/projects/<sanitized>/chapter_<n>/pages/page_<n>.png` + matching `frame.json` | One cropped panel; panel index, OCR text, image-analyzer score, accepted/rejected, replacement candidates. |

- `orchestrator_state.json` is **derived** state for the web UI, written last and atomically; it is **never the source of truth**. The CRIT-3 race is fixed by removing the read-modify-write cycle and switching to per-video status files.
- `STATUS` global in `web_server.py` is removed. The web server reads per-video `video.json` + `orchestrator_state.json` snapshot.

### D3. UI/UX redesign: video-editor paradigm
**Target UI** (in `web/` static assets, served by `web_server.py`):

```
┌───────────────────────────────────────────────────────────────┐
│ Top bar: project title │ run │ approve │ publish │ status    │
├──────────┬────────────────────────────────────┬───────────────┤
│          │                                    │               │
│ Sidebar  │   Preview canvas (1920x1080)       │  Content      │
│ (icons)  │   panel + blurred background      │  Panel        │
│          │   + transport controls             │               │
│  Project │                                    │  Tabs:        │
│  Assets  │   Timeline (Premiere-like)         │   Script      │
│  Frames  │   [─■──■──■──■──■─] audio [▮▮▮▮]   │   Voice       │
│  Script  │                                    │   Subtitles   │
│  Voice   │                                    │   BGM         │
│  Export  │                                    │   Metadata    │
│          │                                    │               │
└──────────┴────────────────────────────────────┴───────────────┘
```

- **Icons**: lucide-react (open-source, MIT, 1500+ icons, tree-shakable). Mapped to sidebar items: `FolderKanban` Project, `Images` Frames, `FileText` Script, `Mic` Voice, `Type` Subtitles, `Music` BGM, `Share2` Export. No emoji. No "Lorem ipsum" placeholder text.
- **State**: React + Zustand (or Vue + Pinia — see D5). The static HTML/JS in `web/` is replaced by a small SPA build. Build output lands in `web/dist/` and is served by the existing `SimpleHTTPRequestHandler` with the MED-2 path-traversal fix (sandbox to `web/dist/`).
- **Timeline**: a horizontal track per asset (panel-video, voice, BGM). Drag-resize clips, zoom the ruler, snap-to-grid. Implemented with `framer-motion` for transitions and a custom canvas/SVG timeline (or `dnd-kit` for drag). No third-party video-editor dependency.
- **Content Panel (right)**: tabs map 1:1 to the `video.json` sub-objects. Edits write back to `video.json` via the existing `/api/save_*` endpoints.
- **Accessibility**: WCAG 2.1 AA — keyboard nav across the timeline, focus rings, ARIA on icon buttons (`<button aria-label="Project">`).
- **Design system**: tokens (colors, spacing, radius, type) in a single `theme.ts` following **ibelick/ui-skills** constraints (opaque, no glassmorphism, no neon, generous whitespace, real contrast ratios).

### D4. NIM decision authority — multi-model ensemble with vote
Hand-off: separate plan (next). This ADR ratifies the design intent:

1. **Model audit** at startup: hit `<nim_base_url>/v1/models`, cache the available model IDs, filter for chat-completion capable ones.
2. **Decision tasks** (script rephrasing, style selection, image-analyser scoring) are routed to the **top 2–3 candidate models** in parallel.
3. **Voting**: for text decisions, run an LLM-as-judge (a 4th model call) on the 2–3 candidates with the source OCR text and a rubric; pick the best. For image scoring, take the mean score + highest-confidence score, break ties by score.
4. **Cost guard**: per-request max-tokens cap, per-day token cap in `config/settings.json` (`nim.decision_max_tokens_per_call`, `nim.decision_daily_token_cap`).
5. **Logging**: every decision logs `{model_ids, prompt_hash, response_hash, winner, judge_rationale}` to `workspace/decision_log.jsonl` for auditability.

### D5. Frontend framework
- **Recommendation: React 19 + TypeScript + Vite** (matches the existing `react_web/` scaffolding visible in the repo).
- Alt: Vue 3 + Vite. Both fit; the choice is operator preference. Default to React unless the user says otherwise.

### D6. Static-asset route fix
The `do_GET` path-traversal surface (MED-2) is fixed by replacing the catch-all `SimpleHTTPRequestHandler` with an explicit allowlist:

```python
SERVE_ROOTS = {
    "/":          "web/dist",
    "/api/...":   <handlers>,
    "/static/":   "web/dist/static",
    "/favicon.ico": None,
}
```

Anything else returns 404. This closes MED-2 in the same change.

---

## 3. Consequences

**Positive**
- One source of truth per concept (Project, Video, Frame); race conditions and state drift eliminated.
- Web UI becomes a real editor instead of a debug form.
- Decision authority has audit trail and cost guard.
- Content-fidelity rule is enforceable end-to-end (OCR → rephrase → render).

**Negative / Risks**
- Frontend rewrite is the largest single change. Mitigation: ship the backend changes (D2, D4, panel blur) first, then the UI in a separate PR behind a feature flag.
- NIM ensemble triples LLM cost per decision. Mitigation: D4 cost guard + caching by `prompt_hash` for repeat decisions.
- Two UIs exist during migration (`web/` legacy + new SPA). Mitigation: SPA replaces `web/` in one PR; `react_web/` is removed.

**Neutral**
- Subtitles are a separate product, not part of the panel video. If the user wants subtitles in the final export, that's a follow-up decision.

---

## 4. Open Questions (need user confirmation)

1. **React vs Vue** for the SPA — defaulting to React to match `react_web/`. Confirm?
2. **Subtitles in final export** — keep as separate SRT, burn in, or both? Default: separate SRT only.
3. **Panel video length** — 4 s per panel (current) or shorter (2.5–3 s) with higher density? Default: 4 s.
4. **NIM ensemble cost cap** — what's the daily budget? Default: 200k tokens/day, configurable.
5. **Per-panel image analyzer** — NIM VLM (`meta/llama-3.2-11b-vision-instruct`) or local (YOLO/CLIP)? Default: NIM VLM, swap-in local later if cost is a concern.

---

## 5. Follow-up ADRs / Plans

| ID | Title | Owner |
|---|---|---|
| ADR-001 (this) | Panel + Flow + UI/UX direction | architect |
| PLAN-001 (`plan_video_panel_blur.md`) | Panel filter chain implementation | planner |
| PLAN-002 (next) | NIM decision authority (audit + ensemble + vote) | planner |
| PLAN-003 (next) | Project/Video/Frame state refactor (D2) | planner |
| PLAN-004 (next) | Web UI SPA migration (D3) | planner |
| ADR-002 (next) | Icon system + ibelick/ui-skills token contract | architect |
