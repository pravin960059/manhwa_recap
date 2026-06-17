# Plan: Web UI SPA Migration (Premiere-like Timeline + Content Panel)

**Date:** 2026-06-07
**Scope:** Replace the current vanilla-HTML UI in `web/` (or `react_web/`) with a single-page application built on **React 19 + TypeScript + Vite + lucide-react + Tailwind v3**. Layout: full-bleed preview on the left, **vertical content panel on the right**, **horizontal timeline at the bottom**, and a **top toolbar**. Reusable components live in `web/src/components/` and follow the **ibelick/ui-skills** opinionated evolving constraints. State is read live from `StateStore` (PLAN-003) via SSE (`/api/state/<run_id>/stream`) + REST fallback.
**Out of scope:** NIM decision layer (PLAN-002), state model (PLAN-003), YouTube upload UI, mobile breakpoints below 1024 px.

---

## 0. Content-Fidelity Rule (locked-in)

> The UI must show the **provenance** of every line on screen. A reviewer clicking any script line in the content panel must be able to:
> 1. See the source frame thumbnail (the original cropped panel).
> 2. See the canonical OCR text.
> 3. See the NIM decision verdict (judge model, candidates, overlap score, timestamp).
> 4. Approve, reject, or rewrite — the rewrite is saved as a new `Video.history[]` entry (PLAN-003).
>
> No UI element may obscure, paraphrase, or hide the source OCR text. The "show source" affordance is a **first-class** button on every scene, not a tooltip.

This plan enforces that contract on every component that displays script content.

---

## 1. Goal

A user can open one URL and:

1. See the current project's chapters and pick one.
2. Watch the live preview update as the orchestrator runs.
3. Open a chapter in the editor and see a Premiere-style layout: preview, content panel, timeline.
4. Click any scene in the timeline to see its source frames, OCR text, NIM decision, and approval controls.
5. Approve / reject / edit any scene — the change persists via `StateStore` (PLAN-003) without a server restart.
6. Resume the orchestrator after a HITL gate without leaving the page.

The whole UI feels like a video editor, not a dashboard. No placeholders, no lorem ipsum, no "coming soon" stubs.

---

## 2. Current Behaviour (baseline)

- `web_server.py` (47 KB) serves a vanilla HTML/JS bundle from `web/`.
- `STATUS` global is the runtime source of truth (in-memory dict; CRIT-3 race; lost on restart).
- No live preview during a run — only the final MP4.
- No scene-level inspection.
- No HITL controls (a script `needs_review` flag is invisible).
- The active project selector is a single dropdown.
- Approve / cancel / replace panel routes exist but the UI affordances are inconsistent (MED-8 "idle" overload).
- Static asset serving is via `SimpleHTTPRequestHandler` (MED-2 path traversal).

The current UI answers "what stage is the pipeline on?" and "give me a final MP4." It does **not** answer "show me scene 14, what is the source, did the NIM ensemble agree, can I rewrite it?"

---

## 3. New Architecture

### 3.1 Layout (Adobe Premiere reference, 1280×800 minimum)

```
┌────────────────────────────────────────────────────────────────────────────────┐
│ TOP TOOLBAR (h-12)                                                             │
│  [Project ▾]  [Chapter ▾]  |  [▶ Run]  [⏸ Pause]  [⏹ Cancel]  |  [Status pill] │
│                                                         [Save] [Approve] [⋮]   │
├──────────────────────────────────────────────┬─────────────────────────────────┤
│                                              │                                 │
│   PROGRAM MONITOR (preview, 16:9)            │   CONTENT PANEL (right, 360px)  │
│   - FFmpeg HLS or <video> of latest preview  │   ┌─────────────────────────┐   │
│   - [Source frames strip] under it           │   │ Scene header            │   │
│                                              │   │ id, status, duration    │   │
│                                              │   ├─────────────────────────┤   │
│                                              │   │ Script line (textarea)  │   │
│                                              │   │ [Show source]           │   │
│                                              │   │  └─ frames + OCR + NIM  │   │
│                                              │   ├─────────────────────────┤   │
│                                              │   │ Voice / Sub / Render    │   │
│                                              │   │ [Approve] [Reject] [⋯]  │   │
│                                              │   └─────────────────────────┘   │
│                                              │   (scrolled list of all scenes) │
├──────────────────────────────────────────────┴─────────────────────────────────┤
│ TIMELINE (h-64)                                                                │
│  Ruler: 00:00 ── 00:30 ── 01:00 ── 01:30 ── 02:00 ── 02:30 ── 03:00            │
│  Tracks:                                                                         │
│   V3 [thumbnail strip]                                                         │
│   V2 [panel thumbnails per scene]                                              │
│   V1 [panel background blur]                                                   │
│   A2 [BGM waveform]                                                            │
│   A1 [voice clips per scene]                                                   │
│   (zoom: [−][+]  snap: ✓  in/out: 01:12.40–02:48.00)                          │
└────────────────────────────────────────────────────────────────────────────────┘
```

Three regions are resizable (right panel 280–560 px; timeline 48–192 px; preview auto-fills).

### 3.2 Tech stack (locked in ADR-001 D5)

- **React 19** (matches `react_web/` scaffolding).
- **TypeScript 5.6+** strict mode.
- **Vite 5** (already in use).
- **Tailwind CSS v3** with tokens bound to `ibelick/ui-skills` opinionated tokens (see §3.5).
- **lucide-react 0.460+** for icons. **No emoji anywhere.**
- **zustand 4** for client state (lightweight, no Provider boilerplate).
- **@tanstack/react-query 5** for server state (SSE tail + REST).
- **react-hook-form 7** + **zod 3** for the content panel forms.
- **react-aria** for keyboard / a11y primitives on the timeline and content panel.
- **vitest 2** + **@testing-library/react 16** for component tests.
- **Playwright 1.48** for the E2E critical-flow test.

### 3.3 Component tree

```
web/src/
  app/
    App.tsx                       ← layout shell (toolbar + main + content + timeline)
    routes.tsx                    ← /  /editor/:chapterId  /runs/:runId
  components/
    layout/
      TopToolbar.tsx
      ContentPanel.tsx
      Timeline.tsx
      ProgramMonitor.tsx
    scenes/
      SceneCard.tsx               ← right-panel scene row (used in ContentPanel scene list)
      SceneDetail.tsx             ← expanded: script, source, NIM verdict, voice/sub/render
      SceneApproveButtons.tsx
    timeline/
      TimelineRuler.tsx
      TimelineTrack.tsx           ← generic; takes TrackKind
      TimelineClip.tsx            ← draggable, resizable
      TimelinePlayhead.tsx
      TimelineZoom.tsx
    forms/
      ScriptEditor.tsx            ← textarea + zod validation
      FrameSourceList.tsx         ← thumbnails + OCR + Show source toggle
    primitives/                   ← ibelick/ui-skills-shaped atoms
      Button.tsx
      IconButton.tsx
      Pill.tsx
      Tooltip.tsx
      Tabs.tsx
      Sheet.tsx
      Toast.tsx
    icons/
      index.ts                    ← re-exports lucide-react with project-specific aliases
  hooks/
    useRunState.ts                ← subscribes to /api/state/<run_id>/stream
    useChapter.ts                 ← /api/projects/<id>/chapters/<chapterId>
    useSceneActions.ts            ← approve/reject/edit
  lib/
    api.ts                        ← fetch wrapper, types
    sse.ts                        ← EventSource helper with auto-reconnect
    schema.ts                     ← zod schemas mirroring PLAN-003 TypedDicts
    time.ts                       ← frame <-> timecode helpers
  styles/
    tokens.css                    ← ibelick/ui-skills tokens (spacing, radius, color, type)
    app.css                       ← global resets
  main.tsx
```

### 3.4 State flow

- **Server state** (chapters, scenes, runs) lives in **react-query**. Keys mirror the PLAN-003 paths (`['chapter', projectId, chapterId]`, `['video', projectId, chapterId, videoId]`, `['run', runId]`).
- **Client state** (selected scene, zoom, in/out, panel widths) lives in **zustand**.
- **Live updates** flow through SSE: `/api/state/<run_id>/stream` emits a `chapter.status` / `scene.render_status` / `scene.text` event whenever `StateStore.upsert_*` writes a file. The hook re-fetches the affected query (or applies a partial patch in-place).
- **Optimistic updates** for approve / reject / edit: mutate the query, send the request, roll back on error with a toast.

### 3.5 Design tokens (bound to ibelick/ui-skills)

```css
/* web/src/styles/tokens.css */
:root {
  /* color */
  --bg-0: #0b0c10;        /* page bg */
  --bg-1: #14161c;        /* surface (timeline, content panel) */
  --bg-2: #1c1f28;        /* raised (cards, list items) */
  --fg-0: #e8eaed;        /* primary text */
  --fg-1: #a8acb3;        /* secondary text */
  --fg-2: #6c7079;        /* tertiary / disabled */
  --accent: #7c5cff;      /* primary action */
  --accent-fg: #ffffff;
  --warn: #f5a524;
  --err:  #ef4444;
  --ok:   #22c55e;
  --review: #f5a524;      /* needs_review badge */

  /* radius */
  --r-1: 4px;   --r-2: 8px;   --r-3: 12px;   --r-4: 16px;

  /* spacing — 4px base, per ibelick */
  --s-1: 4px;   --s-2: 8px;   --s-3: 12px;   --s-4: 16px;
  --s-5: 24px;  --s-6: 32px;  --s-7: 48px;   --s-8: 64px;

  /* type */
  --font-sans: "Inter", system-ui, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, monospace;
  --t-xs: 11px; --t-sm: 12px; --t-md: 14px; --t-lg: 16px; --t-xl: 20px; --t-2xl: 28px;
  --lh-tight: 1.2; --lh-normal: 1.45;

  /* elevation */
  --e-1: 0 1px 2px rgba(0,0,0,.4);
  --e-2: 0 4px 12px rgba(0,0,0,.5);
  --e-3: 0 8px 24px rgba(0,0,0,.6);
}
```

Tailwind config reads these via `theme.extend.colors` / `theme.extend.spacing` so every utility (`bg-bg-1`, `text-fg-1`, `p-s-3`) is token-bound. No hex values inline in components.

### 3.6 Icon system (lucide-react only)

```ts
// web/src/components/icons/index.ts
export {
  Play as PlayIcon, Pause as PauseIcon, Square as StopIcon,
  Save as SaveIcon, Check as ApproveIcon, X as RejectIcon,
  Film as SceneIcon, Image as FrameIcon, Type as TextIcon,
  Mic as VoiceIcon, Subtitles as SubtitleIcon, Music as BgmIcon,
  AlertTriangle as NeedsReviewIcon, Eye as ShowSourceIcon,
  EyeOff as HideSourceIcon, ZoomIn as ZoomInIcon, ZoomOut as ZoomOutIcon,
  Scissors as RazorIcon, Magnet as SnapIcon, ChevronLeft, ChevronRight,
  MoreHorizontal as MoreIcon, Settings as SettingsIcon, RefreshCw as ReloadIcon,
  Loader2 as SpinnerIcon, Upload as UploadIcon, Download as DownloadIcon,
  Trash2 as DeleteIcon, Pencil as EditIcon, Copy as DuplicateIcon,
} from 'lucide-react';
```

ESLint rule: `no-restricted-syntax` for any `<text>` emoji, `console.log`, or string literal matching `/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u` in `web/src/`.

### 3.7 Content Panel — scene detail (the heart of the UI)

For the **selected scene**, `SceneDetail.tsx` renders (in this order, no exceptions):

1. **Header**: `SceneIcon` + `scene_id` + `duration_s` + status pill (`Pill` with `review` color if `needs_review`).
2. **Script line**: read-only `textarea` (editable) with zod validation. Zod schema: `min(1).max(280)` and a **soft warning** if `textOverlapWithSource < 0.30` (Jaccard from PLAN-002).
3. **Show source** button (`EyeIcon` / `EyeOffIcon` toggle). When on, a `FrameSourceList` appears showing:
   - Each frame thumbnail (lazy-loaded via `<img loading="lazy">`).
   - The frame's `ocr_text` (canonical, copy-to-clipboard).
   - The frame's `image_analyzer_score` and the models used.
4. **NIM decision card** (if `scene.text_overlap_with_source` is set): shows the chosen candidate, the losing candidates, the judge model, the Jaccard score, the timestamp. Each row uses `Tooltip` for full model name on hover.
5. **Asset row**: voice (▶ preview), subtitle (▶ preview + SRT download), render status (✓ / ✗ / in-progress spinner).
6. **Actions row**: `ApproveIcon` (✓ primary), `RejectIcon` (✗ destructive), `EditIcon` (open script editor), `MoreIcon` (menu: re-render scene, replace source frame, mark as silent-scene).

All 6 sections are present on every scene. No "if scene is X, hide Y" conditional removal.

### 3.8 Timeline

- `TimelineRuler` shows a 30 fps timecode (`mm:ss.ff`) at 100 ms snap.
- Tracks (top to bottom): V3 source frames, V2 sharp foreground, V1 blurred background, A2 BGM waveform, A1 voice clips. Hidden behind a toggle (default V2 + A1 + A2 visible).
- `TimelineClip` is a `react-aria`-aware draggable, resizable. The duration maps to `scene.duration_s` from `video.json`.
- `TimelinePlayhead` is a 2 px vertical line driven by `requestAnimationFrame` against the program's `currentTime`.
- Zoom: `TimelineZoom` (`−` / `+` buttons + `Cmd/Ctrl+scroll`). Range 10–800 px / second.
- A red badge appears on the clip when `scene.text_needs_review` is true; click jumps the playhead to that scene and selects it in the content panel.

### 3.9 Program Monitor

- `<video>` element pointing at `/api/preview/<run_id>.m3u8` (HLS via `hls.js` for Chromium / native for Safari) **or** the latest generated MP4. Source-of-truth switch is per-user.
- Below the video: a `SceneFilmstrip` — 6 thumbnails of upcoming scenes (next 6 by `scene_id`).
- A **play / pause / step ±1 frame / step ±1 scene** row using `lucide-react` icons.

### 3.10 Top Toolbar

- Left: project dropdown (`Project ▾`), chapter dropdown (`Chapter ▾`).
- Center: stage label (`Stage: scriptwriter`, 1.5 s after the last update, with a `Loader2` spinner when active).
- Right cluster: `PlayIcon` (run), `PauseIcon` (pause), `StopIcon` (cancel), `SaveIcon` (snapshot video), `ApproveIcon` (approve all), `MoreIcon` (settings, export SRT, export MP4, sign out, etc.).
- All icons are `IconButton` (24×24 hit area, 16×16 glyph) — they all have `aria-label`.

### 3.11 Routing

- `/` — project list.
- `/editor/:projectId/:chapterId` — the editor.
- `/runs/:runId` — read-only run viewer.
- React Router 6 data routers. Loaders fetch from `api.ts`; actions call `state_store.upsert_*`.

### 3.12 Accessibility (WCAG 2.2 AA)

- Keyboard: full editor usable without a mouse.
  - `J/K/L` — prev / pause / next scene (Premiere convention).
  - `Space` — play/pause.
  - `I/O` — set in/out.
  - `Cmd/Ctrl+S` — save script.
  - `Cmd/Ctrl+Enter` — approve scene.
- Focus rings (`outline: 2px solid var(--accent)` on `:focus-visible`).
- Every `IconButton` has `aria-label`.
- Color contrast ≥ 4.5:1 for text, 3:1 for UI (verified in `verify_ui_contrast.test.ts`).

---

## 4. Code Changes (file-by-file)

### 4.1 NEW: `web/src/` (entire tree above)

About 3,500 lines of TS/TSX.

### 4.2 `web_server.py`

- Serve `web/dist/` (Vite build) instead of the old `web/`.
- Add `/api/state/<run_id>/stream` SSE endpoint that tails `run.json` + `chapter.json` + `video.json` (using `watchdog` to be cross-platform) and emits events on change.
- Add `/api/preview/<run_id>.m3u8` route that returns 404 if no preview exists yet.
- Add `/api/scenes/<project_id>/<chapter_id>/<video_id>/<scene_id>/approve|reject|edit` REST endpoints that call `StateStore` (PLAN-003).
- Static serving (MED-2) via explicit `SERVE_ROOTS` allowlist (ADR-001 D6).

### 4.3 `vite.config.ts`

- Proxy `/api/*` and `/api/state/*/stream` to `http://localhost:8000` in dev.
- `build.outDir = 'dist'`.

### 4.4 NEW: `web/tests/`

- `SceneCard.test.tsx` — renders scene with all 6 sections.
- `SceneDetail.test.tsx` — Show source toggle reveals OCR.
- `Timeline.test.tsx` — drag clip; assert duration updates.
- `useRunState.test.ts` — mock SSE; assert re-fetch on event.
- `verify_ui_contrast.test.ts` — walks the DOM, asserts every text node's contrast ratio.
- `verify_ui_a11y.test.ts` — axe-core a11y scan, zero serious violations.

### 4.5 NEW: `e2e/editor.spec.ts` (Playwright)

Critical-flow E2E:
1. Open the editor for `martial_streamer / chapter_2`.
2. See the chapter load with 28 scenes.
3. Click scene 14; see the source frames + OCR text + NIM decision.
4. Click Approve; assert the scene status pill flips to `approved`.
5. Reload the page; assert the approval persisted (no in-memory only).
6. Press `J/K/L`; assert the selection moves.
7. Trigger a fake orchestrator run via a test hook; assert the live preview updates.

---

## 5. Verification

| Check | How |
|---|---|
| All 6 sections present in `SceneDetail` | `SceneDetail.test.tsx` snapshots the DOM. |
| No emoji, no placeholder, no "TBD" | ESLint rule + grep across `web/src/`. |
| Token-bound colors only | ESLint rule forbids hex literals in `web/src/` outside `tokens.css`. |
| Icons come from lucide-react | ESLint rule forbids raw SVG imports in components. |
| Keyboard a11y | `verify_ui_a11y.test.ts` (axe-core, zero serious). |
| Contrast | `verify_ui_contrast.test.ts` (4.5:1 / 3:1). |
| SSE live updates | `useRunState.test.ts` — mock SSE; assert re-fetch + UI update. |
| Approve persists | `e2e/editor.spec.ts` step 5. |
| Live preview | `e2e/editor.spec.ts` step 7. |
| Backwards compat (old web/) | The old `web/` is moved to `web_legacy/` and not served; static asset route allowlist explicitly excludes it. |
| Bundle size | `vite build` produces `dist/` ≤ 350 KB gzipped (excluding HLS.js which is loaded on demand). |
| LCP ≤ 2.5 s on a fresh load | Lighthouse CI in `e2e/lighthouse.spec.ts`. |

---

## 6. Open Questions (need user confirmation)

1. **HLS preview** — true HLS via `hls.js` (best for long chapters; +50 KB), or just a `<video src="latest.mp4">` and re-encode on each scene change (simpler; slower UX)? Default: **HLS for chapters > 5 min, mp4 otherwise**, switched at runtime.
2. **Vertical (9:16) layout** — separate `/editor/vertical/:projectId/:chapterId` route, or one adaptive layout that reshapes at < 1024 px viewport? Default: **separate route** (cleaner; matches the "two products" stance in ADR-001).
3. **HITL workflow** — single Approve button per scene + a global Approve All, or also a "reject and regenerate" button that calls back into the NIM decision layer? Default: **Approve, Reject (with reason), Regenerate** per scene + Approve All in toolbar.
4. **Timeline precision** — 30 fps (matches output) or full millisecond? Default: **30 fps** with sub-frame hover readout.
5. **Dark mode only, or also light**? Default: **dark only** for v1 (matches the editor convention; +light is a v2 with theme switching).
6. **Auth** — single-user or multi-user with project-level ACLs? Default: **single-user** for v1; the v0 `STATUS` global has no auth either, so this is a status-quo move. (A real fix is out of scope for this plan; flagged as ADR follow-up.)

---

## 7. Stage Gates

| Gate | Pass criteria |
|---|---|
| G1 — All 6 sections present | `SceneDetail.test.tsx` snapshot + assertion that each section's `data-section` attribute exists. |
| G2 — No emoji / placeholder | ESLint rule + grep returns 0 matches in `web/src/`. |
| G3 — Token-bound | No hex outside `tokens.css`; enforced by ESLint. |
| G4 — Icons from lucide | No raw SVG imports in components; enforced by ESLint. |
| G5 — A11y | `verify_ui_a11y.test.ts` — zero serious / critical axe violations. |
| G6 — Contrast | `verify_ui_contrast.test.ts` — 100% pass at 4.5:1 / 3:1. |
| G7 — E2E critical flow | `e2e/editor.spec.ts` passes all 7 steps. |
| G8 — Live preview via SSE | `useRunState.test.ts` + manual: start orchestrator, see timeline clips appear within 2 s of each scene finishing. |
| G9 — Persisted approvals | `e2e/editor.spec.ts` step 5. |
| G10 — Lighthouse | `e2e/lighthouse.spec.ts`: LCP ≤ 2.5 s, CLS ≤ 0.1, TBT ≤ 200 ms. |
| G11 — Backwards compat | Old `web/` moved to `web_legacy/`; `SERVE_ROOTS` allowlist excludes it; no broken links from the SPA. |

---

## 8. Rollout

1. Scaffold `web/src/` (React 19 + Vite + TS strict + Tailwind + tokens.css + ESLint rules).
2. Build primitives in `components/primitives/` first (Button, IconButton, Pill, Tooltip, Tabs, Sheet, Toast).
3. Build `app/App.tsx` shell + `routes.tsx`.
4. Build the **read-only** version of `SceneCard`, `SceneDetail`, `Timeline`, `ProgramMonitor` against stub data (no orchestrator integration).
5. Wire `useChapter` + `useSceneActions` against `StateStore` REST endpoints.
6. Wire `useRunState` SSE against `/api/state/<run_id>/stream`.
7. Add `SceneApproveButtons` + write-back to `StateStore`.
8. Add keyboard shortcuts.
9. Add the E2E test.
10. Behind a flag `web.use_spa=true` (default false in v1 rollout) ship the new build to `web/dist/`. Old `web/` moved to `web_legacy/`.
11. After a week of soak, remove the flag and the legacy files.
12. Document the architecture in `docs/web_ui_architecture.md` (separate doc).
