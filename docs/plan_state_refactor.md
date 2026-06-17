# Plan: Project / Video / Frame State Refactor

**Date:** 2026-06-07
**Scope:** Replace the current `orchestrator_state.json` blob + `STATUS` global in `web_server.py` + scattered per-agent JSON writes with a layered, file-locked, atomic-write state model. Each layer has a single source of truth and a clear contract for who writes it.
**Out of scope:** UI rendering (covered in PLAN-004), NIM decision layer internals (covered in PLAN-002), YouTube/Edge-TTS details.

---

## 0. Content-Fidelity Rule (locked-in)

> The state model must preserve every OCR'd panel text, every script revision, and every NIM decision verdict — **losslessly and append-only where appropriate**. The audit trail is part of the content-fidelity contract: if a reviewer later asks "where did this line come from?", the answer must be recoverable from disk.
>
> Specifically: `frame.json` carries the **canonical OCR text** for the panel; the script (`video.json` → `scenes[].text`) is **derived** and must reference the frame ids it was derived from. If a future tool rewrites a script, the previous script is kept in `video.json.history[]` with a `derived_from` pointer to the frame ids.

This plan writes the schema to make that contract enforceable.

---

## 1. Goal

A single, layered state model that:

1. Eliminates the race condition on `orchestrator_state.json` (CRIT-3).
2. Removes the `STATUS` global in `web_server.py` (47 KB monolith; closes MED-7 + MED-8).
3. Makes the orchestrator **recoverable from a crash** at any stage (currently: partial writes + lost logs).
4. Makes the UI (PLAN-004) read directly from disk, not from a global in-memory dict.
5. Preserves the full audit chain: page → frame → OCR → script → NIM decision → render.

---

## 2. Current Behaviour (baseline)

| Layer | Where it lives today | Problems |
|---|---|---|
| Project config | `config/settings.json` | Hardcoded NIM key (CRIT-1); non-atomic writes from CLI flag (HIGH-2). |
| Active project / chapter | `config/settings.json: active_project`, `active_chapter` | Multiple writers; no version. |
| Per-page state | `workspace/.../chapter_<n>/page_<n>.json` | Writes happen mid-pipeline; no lock; partial state on crash. |
| Pipeline runtime | `workspace/orchestrator_state.json` | Race between `orchestrator.py` and `web_server.py` (CRIT-3). Format is ad-hoc; `STATUS` global is the consumer. |
| Per-run UI snapshot | `STATUS` dict in `web_server.py` (in-memory) | Lost on server restart; no file backing; logs unbounded (MED-1). |
| Final outputs | `output/chapter_<n>.mp4`, `workspace/.../final_script.txt` | `final_script.txt` is a flat dump; no scene-level metadata for the new UI. |

A typical "what is happening right now?" query from the UI requires: read `orchestrator_state.json` + read `STATUS` global + re-read `config/settings.json`. Three sources, all mutable, no consistency.

---

## 3. New Architecture

### 3.1 Layered state (4 levels)

```
LEVEL 0 (config, repo-tracked, low-churn)
  config/settings.json                   ← sole writer: orchestrator (CLI flags) + .env overlay
  config/.env                            ← secrets (NIM key, OAuth client secrets)
  workspace/projects/<project>/.gitignore← output, never committed

LEVEL 1 (project, lives in workspace/, append-only)
  workspace/projects/<project>/
    project.json                         ← project-level metadata; rewritten atomically

LEVEL 2 (chapter, lives in workspace/, append-only per page)
  workspace/projects/<project>/chapter_<n>/
    chapter.json                         ← chapter-level: status, page_count, totals
    pages/
      page_<id>.png                      ← rendered page (PyMuPDF)
      page_<id>.frame.json               ← per-frame: OCR text, image-analyzer score, VLM verdict
      page_<id>.cropped/                 ← cropped panels (per crop index)

LEVEL 3 (video, lives in workspace/, append-only per scene)
  workspace/projects/<project>/chapter_<n>/videos/<video_id>/
    video.json                           ← video-level: script, scenes, render status
    render.log                           ← FFmpeg invocation log
    decision_log.jsonl                   ← NIM decision verdicts (see PLAN-002)
    frames/                              ← per-scene frame snapshots for the timeline UI

LEVEL 4 (runtime, lives in workspace/, ephemeral)
  workspace/runtime/<run_id>/
    run.json                             ← live orchestrator state; rotated per run
    stage.log                            ← stage-level log
    pid                                  ← orchestrator PID
```

### 3.2 Schemas (JSON Schema-lite, written as Python TypedDicts in `agents/state.py`)

#### `project.json`

```python
class Project(TypedDict):
    id: str                       # "martial_streamer"
    title: str
    genre: str
    created_at: str               # ISO 8601
    updated_at: str
    schema_version: int           # 1
    chapters: list[ChapterRef]    # lightweight refs; full data in chapter.json
    style: str                    # "epic_action" | "romance" | ... (from STYLE_PROMPTS)
    voice: str                    # "en-US-GuyNeural"
    default_video_format: str     # "landscape" | "vertical"
```

#### `chapter.json`

```python
class Chapter(TypedDict):
    id: str                       # "chapter_2"
    number: int
    title: str
    pdf_path: str
    page_count: int
    status: Literal["pending","extracting","scripting","voice","subtitles","compiling","done","failed","needs_review"]
    started_at: str | None
    finished_at: str | None
    error: str | None
    totals: dict[str, int]        # {"pages": 24, "frames": 312, "scenes": 28}
```

#### `page_<id>.frame.json`

```python
class Frame(TypedDict):
    frame_id: str                 # "page_2_p3"
    page_id: str                  # "page_2"
    panel_index: int              # 0-based within the page
    bbox: list[int]               # [x1, y1, x2, y2]
    png_path: str                 # pages/page_<id>.cropped/panel_<i>.png
    ocr_text: str                 # canonical OCR'd text (CONTENT-FIDELITY SOURCE)
    ocr_engine: str               # "easyocr" | "tesseract"
    ocr_confidence: float
    image_analyzer_score: float   # from NIM VLM (PLAN-002 decide_image)
    image_analyzer_models: list[str]
    nsfw_check: Literal["safe","flagged","skipped"]
    needs_review: bool            # set when image-analyzer score < image.min_panel_score
    review_reason: str | None
```

#### `video.json`

```python
class Video(TypedDict):
    video_id: str                 # "v_2026_06_07_001"
    project_id: str
    chapter_id: str
    format: Literal["landscape","vertical"]
    status: Literal["pending","scripting","voice","subtitles","compiling","done","failed","needs_review"]
    created_at: str
    updated_at: str
    style: str
    voice: str
    music_genre: str | None
    scenes: list[Scene]
    history: list[VideoSnapshot]  # append-only script revisions
    derived_from_frame_ids: list[str]  # all frame ids the script references

class Scene(TypedDict):
    scene_id: str                 # "s_001"
    derived_from: list[str]       # frame ids this scene rephrases (CONTENT-FIDELITY CONTRACT)
    ocr_source_hash: str          # sha256 of concatenated OCR text
    text: str                     # current script line (rephrased)
    text_overlap_with_source: float   # Jaccard (set by NIM decision layer, PLAN-002)
    text_needs_review: bool
    voice_path: str | None
    subtitle_path: str | None
    bg_panel_path: str            # blurred background panel
    fg_panel_path: str            # sharp foreground panel
    duration_s: float
    render_status: Literal["pending","done","failed","skipped"]
    skip_reason: str | None       # e.g. "empty_ocr" → [SILENT SCENE]
```

#### `run.json` (runtime)

```python
class Run(TypedDict):
    run_id: str                   # "r_2026_06_07_001"
    started_at: str
    updated_at: str
    status: Literal["running","done","failed","cancelled"]
    current_stage: str | None     # "extractor" | "scriptwriter" | ...
    current_chapter_id: str | None
    current_video_id: str | None
    pid: int
    log_tail: list[str]           # last 100 log lines (rotated to stage.log)
```

### 3.3 Module: `agents/state.py` (NEW)

Single chokepoint for all state I/O. Each level gets a typed accessor.

```python
class StateStore:
    def __init__(self, workspace_root: Path): ...
    def project(self, project_id: str) -> Project: ...
    def upsert_project(self, project: Project) -> None: ...
    def chapter(self, project_id: str, chapter_id: str) -> Chapter: ...
    def upsert_chapter(self, project_id: str, chapter_id: str, patch: dict) -> Chapter: ...
    def frame(self, project_id: str, chapter_id: str, page_id: str, frame_id: str) -> Frame: ...
    def upsert_frame(self, project_id: str, chapter_id: str, page_id: str, frame_id: str, patch: dict) -> Frame: ...
    def video(self, project_id: str, chapter_id: str, video_id: str) -> Video: ...
    def upsert_video(self, project_id: str, chapter_id: str, video_id: str, patch: dict) -> Video: ...
    def append_scene(self, project_id: str, chapter_id: str, video_id: str, scene: Scene) -> None: ...
    def snapshot_video(self, project_id: str, chapter_id: str, video_id: str) -> None:
        """Append current video.scenes to history with derived_from_frame_ids + timestamp."""
    def run(self, run_id: str) -> Run: ...
    def start_run(self, run_id: str, chapter_id: str, video_id: str) -> Run: ...
    def finish_run(self, run_id: str, status: str, error: str | None = None) -> Run: ...
```

Key invariants:

- **Atomic writes**: every `upsert_*` writes to `<file>.tmp` then `os.replace()` — never partial JSON on disk.
- **Per-file lock**: `fcntl.flock(LOCK_EX)` on Linux/macOS; `msvcrt.locking()` on Windows (via a small `agents/_filelock.py` shim).
- **JSON schema check on read**: each accessor validates against the TypedDict; raises `StateCorrupt` with a recovery suggestion.
- **No global state**: `StateStore` is constructed once per process (orchestrator, web server, CLI). The web server holds it in a request handler context, not a module global.

### 3.4 Migration: `orchestrator_state.json` → `run.json` + `chapter.json` + `video.json`

A one-shot migrator in `agents/state_migrate.py`:

```python
def migrate_workspace(workspace_root: Path) -> MigrationReport:
    """Read every orchestrator_state.json + chapter_*/page_*.json + final_script.txt.
    Write the equivalent layered state. Keep a backup at workspace/_migration_backup_<ts>/.
    """
```

Runs on first boot after the upgrade if `workspace/.state_migrated` is missing. Idempotent (re-running on already-migrated state is a no-op).

### 3.5 Removing `STATUS` in `web_server.py`

- `STATUS` global → `StateStore.run(self.active_run_id).snapshot()`.
- The route handlers (`/api/run`, `/api/approve_chapter`, `/api/cancel`) call `state_store` directly.
- `/api/projects` returns a list of `Project` summaries (id, title, chapters, last updated).
- `/api/save_script` becomes `state_store.upsert_video(...)` + `state_store.snapshot_video(...)`.
- `/api/crop_panel` and `/api/replace_panel` become `state_store.upsert_frame(...)` patches.

The migration is mechanical: every place that today does `STATUS["x"] = y` becomes a `state_store.upsert_*` call.

---

## 4. Code Changes (file-by-file)

### 4.1 NEW: `agents/state.py`

TypedDicts + `StateStore` class + `_filelock` shim. ~600 lines. Pure I/O + validation; no business logic.

### 4.2 NEW: `agents/state_migrate.py`

Reads the legacy layout; writes the new layout; backup; idempotent flag file. ~200 lines.

### 4.3 `agents/orchestrator.py`

- Replaces all `json.dump(..., "orchestrator_state.json")` with `state_store.upsert_chapter(...)` / `state_store.upsert_run(...)`.
- Boot path: build a `StateStore`; run `state_migrate` if needed; read `chapter.json` to know what to do next.
- Replaces the `while True` poll (CRIT-4) with a thread-safe cancel + timeout pattern: `run_cancel_event = threading.Event()`; `orchestrator.step(...)` checks the event between stages. The web server sets the event on `/api/cancel`.
- New `orchestrator_state.json` writes **stop**; the `StateStore` becomes the source of truth.

### 4.4 `agents/agent1_extractor.py`

- `frame_writer.write_frame(...)` becomes `state_store.upsert_frame(...)`.
- After every page is extracted, `state_store.upsert_chapter(..., {"status": "extracting", "totals": {...}})`.

### 4.5 `agents/agent2_scriptwriter.py`

- For every scene generated: `state_store.append_scene(...)` with `derived_from` = the frame ids the scene rephrases (PLAN-002 supplies these).
- On HITL: `state_store.upsert_video(..., {"scenes[scene_id].text_needs_review": True})`.
- On script revision: `state_store.snapshot_video(...)` before the new `scenes` are written.

### 4.6 `agents/agent3_voice.py` / `agents/agent4_subtitles.py` / `agents/agent5_compiler.py`

- Each writes its artefact path back to the scene via `state_store.upsert_video(...)`.
- `agent5_compiler.py` finalises with `state_store.upsert_chapter(..., {"status": "done", "finished_at": ...})`.

### 4.7 `web_server.py`

- Delete the `STATUS` global; replace with `state_store` instance (constructed at server start).
- Every `/api/...` route handler reads from / writes to `state_store`.
- Add `/api/state/<run_id>/stream` SSE endpoint that tails `run.json` + `stage.log` for the UI (replaces the in-memory STATUS log).
- Static asset serving (MED-2) hardened via the explicit `SERVE_ROOTS` allowlist from ADR-001 D6.

### 4.8 `run_pipeline.py` + `download_manhwa.py`

- Read `config/settings.json` once via `state_store`; atomic write via `state_store.upsert_project(...)` (no more non-atomic settings writes from CLI flags; HIGH-2 closed).

### 4.9 `verify_manhwa_pipeline.py`

- New `test_state.py` next to it: spawns a StateStore against a tmp dir, runs 50 concurrent upserts across 4 threads, asserts no torn writes, asserts the lock works.

---

## 5. Verification

| Check | How |
|---|---|
| Atomic write (no torn JSON) | Crash mid-write (kill -9 the writer); on boot, the file is either the old or the new content, never partial. Test: `verify_state_atomic_write.py` writes 1,000 times while another process SIGKILLs the writer at random. |
| Concurrent writers don't lose updates | 4 threads × 50 upserts to the same file; final file has all 50 updates. |
| Crash recovery | Kill orchestrator mid-pipeline; restart; orchestrator resumes from the last `chapter.json.status` it wrote. |
| State corruption detection | Manually corrupt one frame.json (invalid JSON); on read, the accessors raise `StateCorrupt` with a clear message. |
| Migration is lossless | `state_migrate` on a populated legacy workspace produces a new workspace where `project.json`, every `chapter.json`, every `page_*.frame.json`, every `video.json` carries the same data as the legacy `chapter_*/page_*.json` and `orchestrator_state.json`. |
| Web server reads from disk | Start the server, no orchestrator running; the UI shows the last `video.json` from disk. |
| No more `STATUS` global | `grep -n '^STATUS' web_server.py` returns 0 matches. |
| No more `orchestrator_state.json` writes | `grep -rn 'orchestrator_state' agents/ web_server.py` returns only read-only references. |
| Audit chain intact | For any line in the final script, you can trace `scene.derived_from` → `frame.frame_id` → `frame.ocr_text` → `frame.png_path` → original PDF page. |

---

## 6. Open Questions (need user confirmation)

1. **Backwards-compat window** — keep reading `orchestrator_state.json` for 1 release, or hard-cut? Default: **hard-cut** with the one-shot migrator; flag file `workspace/.state_migrated` controls re-runs.
2. **Where does `decision_log.jsonl` live** — under `video.json/` or top-level `workspace/decision_log.jsonl`? Default: per-video, so a single video is self-contained.
3. **PID file** — needed for `kill -0` checks from the web server? Default: **yes**, written to `workspace/runtime/<run_id>/pid`.
4. **Schema versioning** — bump `schema_version` to 1 and add a `_migrations/` table for forward-compat? Default: **yes**, with a `state_migrate --to-version 2` upgrade path reserved.
5. **State store in tests** — every test creates a fresh tmp workspace, or share one with cleanup? Default: **fresh tmp per test** (slower but isolated).

---

## 7. Stage Gates

| Gate | Pass criteria |
|---|---|
| G1 — Atomic write | `verify_state_atomic_write.py` passes 100/100 crash-injection iterations. |
| G2 — Concurrent safety | 4-thread × 50-upsert test passes; final file has all 50 updates. |
| G3 — Migration lossless | `state_migrate` on the existing `workspace/projects/martial streamer/chapter_2` produces a new layout with byte-equivalent content for the OCR text and the script. |
| G4 — `STATUS` global removed | `grep -n '^STATUS' web_server.py` returns 0. |
| G5 — Web server reads from disk | Manual: start server cold, no orchestrator, the UI shows the last run's state. |
| G6 — Crash recovery | Kill -9 the orchestrator mid-`agent5_compiler.py`; restart; pipeline resumes from the last `chapter.json.status`. |
| G7 — Audit chain | For 3 random scenes, `scene.derived_from` → `frame.ocr_text` returns the original OCR text. |

G7 is the content-fidelity test for the state model.

---

## 8. Rollout

1. Land `agents/state.py` + `agents/_filelock.py` + `agents/state_migrate.py`.
2. Land the new schemas in the four `*_store` accessors with empty `workspace/_schema_v1/`.
3. Land the orchestrator changes behind `state.use_layered_state=true` (default false). Old path still works.
4. Land the web server changes behind the same flag.
5. Run the migrator on a copy of the production workspace; visually diff the new layout.
6. Flip the flag to true; remove the legacy write paths in a follow-up PR.
7. Document the new layout in `docs/state_model.md` (separate doc; not part of this plan).
