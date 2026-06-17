# ADR-003: State Schema Versioning & Migration Strategy

**Date:** 2026-06-07
**Status:** Proposed
**Deciders:** assistant (authored), user (to ratify)
**Supersedes:** none
**Superseded by:** none
**Related:** ADR-001 (D2 — state refactor), PLAN-003 §0, §3, §4, §7, ADR-002 (icon/tokens — analogue of this ADR for the UI layer)

---

## 1. Context

The state refactor (PLAN-003) splits the single `orchestrator_state.json` blob into a four-level layered layout: `config / project / chapter / video / runtime`. Each level has its own JSON document. Each document has a schema. Each schema will, inevitably, change.

Right now, if you change a schema, two failure modes follow:

1. **Forward incompatibility** — an old reader can't parse a new file. The user opens a project that was last saved under the old schema and the app crashes on `KeyError`.
2. **Forward loss** — a new reader silently drops fields it doesn't know about. The user updates, runs, and the chapter silently loses its `scene.derived_from` audit chain because the new code "didn't need it."

The state refactor also introduces a **legacy → new layout migration** as a one-shot script. After the first migration lands, the migrator is the precedent for every future schema bump. If we get the precedent wrong, every future bump is a fight; if we get it right, every future bump is a script.

The current orchestrator has no schema at all. State is whatever the code happens to write; readers tolerate missing keys via `dict.get(k, default)`. This is the worst of both worlds: the surface area of breakage is unbounded, and the failure mode is silent.

We need a versioning contract **before** the state refactor lands, because the refactor is the first document that needs a version stamp.

---

## 2. Decision

We adopt a **strict, append-only, single-direction** versioning model:

### 2.1 Every document carries a `schema_version` integer

- Every JSON document on disk (`project.json`, `chapter.json`, `page_<id>.frame.json`, `video.json`, `run.json`, `decision_log.jsonl` records) has a top-level `"schema_version": N` field, where `N` is a positive integer.
- The integer is **monotonically increasing** in the file's history. Once a version is published, that integer value is never reused for a different schema.
- The integer is **never missing**. A document without `schema_version` is treated as version 0 (the implicit pre-history state) and is migrated as such.
- The integer is **authoritative**. The reader compares the document's `schema_version` against its own in-code `SCHEMA_VERSION` constant and routes to a migrator if they differ.

### 2.2 Migration is a registered chain

- `agents/state_migrations/__init__.py` exports an ordered list `MIGRATIONS: list[Migration]`, where `Migration = (from_version: int, to_version: int, fn: Callable[[dict], dict])`.
- The migrator finds the first migration whose `from_version` matches the document, applies it, and recurses until it reaches the current `SCHEMA_VERSION`. The chain is **linear** — every bump moves from N to N+1, no skip-version merges.
- Each migration function is a **pure function** `(dict) -> dict`. No I/O, no globals, no side effects. This is what makes the chain testable in isolation.
- Each migration has a **unit test** in `tests/state/test_migrations.py` that round-trips a document from each `from_version` and asserts the post-migration document matches the snapshot committed at the same commit.
- Migration code is **append-only** — a published migration is never edited after merge. If a migration is buggy, the fix is a *new* migration that moves from the buggy intermediate version to a corrected version.

### 2.3 Breaking changes require a major version bump; the `0.x → 1.0` cut is the legacy → layered migration

- Until `SCHEMA_VERSION` reaches 1, the project is in "beta." Any bump is allowed without a deprecation window.
- The migration from legacy `orchestrator_state.json` to layered `project.json` / `chapter.json` / `video.json` lands as `version 0 → version 1`. After that cut, version 1 documents are what every reader must support.
- From version 1 onward, **breaking changes** (renames, removals, type changes, semantic changes) require a new migration. **Additive changes** (new optional fields) are also migrations but are zero-effort `lambda d: d` passthroughs.
- A breaking change is allowed to land in the same commit as the migration that handles it, because the migrator is the contract — the *reading* code only ever sees the post-migration shape. The chain is what guarantees that.

### 2.4 Rollback is the migrator chain run in reverse

- Rollback is a **first-class operation**, not an afterthought. `state_store.rollback(target_version=N)` runs the chain in reverse, applying each migration's `inverse()` if provided.
- Every migration registers both `forward(doc)` and `backward(doc)`. The backward function is the default `lambda d: raise NotImplementedError` until someone needs it; once a rollback is performed, the backward must be written and tested.
- Rollback is **only** allowed for documents on disk. In-memory state is rebuilt from disk after rollback.
- Rollback is **never** automatic. A human (or a CI test) must invoke it.

### 2.5 Failed migration is recoverable, never silent

- A migration that raises is **caught** by the migrator, the original document is **backed up** to `<path>.corrupt-<timestamp>.json`, the failure is **logged** to the run's `stage.log`, and the reader is given a `StateCorrupt` exception with a human-readable message.
- The migrator never overwrites the input file in-place. The flow is: read → migrate → write `.tmp` → `os.replace` → done. The original is preserved on the failed-write path.
- The reader does **not** fall back to "best-effort" parsing. If the migration didn't complete, the reader refuses to load.

### 2.6 The schema is the test, the test is the schema

- Each document's schema is expressed as a **Zod schema** (TypeScript) for the SPA side and a **Pydantic model** (Python) for the orchestrator side. The two are kept in sync via a generated `docs/state_schemas.md` table that maps each field to its type and its version-of-introduction.
- A drift test (`tests/state/test_schema_drift.py`) runs in CI and fails if the Pydantic model and the Zod schema disagree on a field's type or required-ness.
- A round-trip test (`tests/state/test_round_trip.py`) writes a fixture document at the current version, reads it back, and asserts deep equality.

### 2.7 The `decision_log.jsonl` is append-only and version-stamped per record

- Each `decision_log.jsonl` line carries `"schema_version": N` and a per-record `"id"` (UUIDv7) for stable identification across rotations.
- The log is rotated daily (PLAN-002 §5.3). Rotated logs are compressed (`gzip`) and named `decision_log.<UTC-date>.jsonl.gz`. The rotation is itself a state change and is recorded in the next `run.json` as `"decision_log_rotation": [...]`.
- Old records are **never rewritten**. If a record was wrong, the next record supersedes it via `"supersedes": "<old-id>"`. The full history is preserved; readers follow the supersession chain to find the current value.

---

## 3. Why these choices

### 3.1 Why `schema_version` as an integer, not semver

- We don't have public consumers of these schemas (no SDK, no third-party reader). Semver's "public API" abstraction costs us nothing here.
- A monotonic integer makes the migrator chain trivial to express: find the first `Migration(from_version=N)` where `N == doc.schema_version`, apply, recurse.
- The integer survives accidental downgrade attempts (a downgrade would have to *remove* a migration from the chain, which is forbidden by §2.2). Semver would let `1.2.0` look like a downgrade of `1.10.0` to a naive integer comparator.

### 3.2 Why append-only migrations

- This is the database-migration pattern (Flyway, Alembic, sqitch, golang-migrate) adapted to in-tree JSON. It's well-trodden and well-understood.
- The alternative — a single "migrate to current" function that's rewritten every time — is what every codebase starts with and what every codebase regrets. The regret shows up at the 4th or 5th schema bump, when the legacy reader can no longer load the data and the team has to choose between rewriting history or forking the reader.
- Append-only means a reader at version N+5 can still load a document at version N+2, as long as the chain is intact. That's the property that makes the audit chain (PLAN-003 G7) trustworthy.

### 3.3 Why the migrator writes `.tmp` and `os.replace`s

- A reader may be in the middle of parsing the file. An in-place rewrite that the reader is reading from would corrupt the parse. The `os.replace` atomic-rename pattern is the standard POSIX answer to this.
- On Windows, `os.replace` is atomic on the same volume. The state documents all live under `workspace/`, which is a single volume, so this holds.
- The `.corrupt-<timestamp>.json` backup is the safety net for the migration-then-fail case. A reviewer can diff the original against the failed output to see what went wrong.

### 3.4 Why both Pydantic and Zod

- The orchestrator is Python. The SPA is TypeScript. Each side has a schema validator that integrates with the rest of its stack (Pydantic for FastAPI-style validation, Zod for react-hook-form).
- The drift test is what keeps them honest. If a field's type changes in Pydantic and the Zod schema isn't updated, the drift test fails in CI before the change merges. This is a small cost — a single generated `state_schemas.md` and a single drift test — for a guarantee that the two schemas don't silently disagree.
- The alternative — having only the Python side or only the TypeScript side — means one side has a weaker contract. Either the SPA silently accepts malformed data from a buggy orchestrator, or the orchestrator silently accepts malformed data from a buggy SPA.

### 3.5 Why rollback is a first-class operation

- We have not yet had a case where a rollback is needed. We will. The first time someone ships a migration that drops a field, someone will want the field back, and the answer cannot be "rewrite the document from a backup."
- The first-class treatment means the rollback path is exercised in tests from day one. By the time the first real rollback is needed, the path is well-trodden, not a panicked refactor.
- This is also what makes the audit chain trustworthy. A reader that says "this document was last seen at version 4 on 2026-06-07" can be rolled back to that state and the audit chain is preserved. Without rollback, the audit chain is forward-only and any forward bug is permanent.

### 3.6 Why `decision_log.jsonl` is append-only with supersession

- The decision log is the **provenance** of the script. PLAN-002 §0 (content-fidelity) and PLAN-004 §0 (UI provenance) both rest on the assumption that the decision log is forever readable.
- A "compact the log" operation would lose the reasoning behind a decision. A "rewrite a record" operation would lose the audit chain.
- Supersession (each new decision references the old one) is the JSON-lines analogue of event-sourcing. The full reasoning chain is preserved; readers walk the chain to find the current value.

---

## 4. Consequences

### 4.1 Positive

- **Forward compat is mechanical.** When a new field is added, the migration is a one-liner passthrough. When a field is renamed, the migration is a one-liner rename. No more "is anyone still reading the old shape?" anxiety.
- **Rollback is free** once the first migration lands. The cost is `lambda doc: ...` per migration; the benefit is "we can undo anything, anytime."
- **The audit chain is forward-stable** for the lifetime of the project. Documents at version 1 are still readable in version 47.
- **Drift between Pydantic and Zod is caught at CI time**, not at "the SPA crashed because the orchestrator returned a string instead of a number" time.
- **One source of truth for the schema** (the generated `state_schemas.md`); both sides import their types from a single naming convention.

### 4.2 Negative / costs

- **Every new field is a migration.** The `lambda d: d` passthroughs are cheap, but they still require a unit test that asserts the passthrough is correct. A "no-op migration" is a real piece of code.
- **Rollback code is written speculatively.** Most migrations will never be rolled back. The `backward()` function is a small tax on every migration; the value is the first time someone actually needs it.
- **Pydantic + Zod drift is a new failure mode.** A field that exists in Python but not in TypeScript (or vice versa) is a real bug, not a hypothetical one. The drift test catches it, but only if the test is in CI.
- **Append-only means the chain grows forever.** The chain is in code, not data, so the cost is git history bloat, not runtime. Acceptable.
- **The `decision_log.jsonl` is forever.** A daily-rotated log accumulates at ~10 KB / day (one decision per scene × 30 scenes × ~300 bytes) → ~3.6 MB / year → trivial. But the principle of "never rewrite" applies to all derived data; if we add a similar audit log elsewhere, the same rule applies.

### 4.3 Neutral

- The `schema_version` field is one more byte per document. Negligible.
- The `state_schemas.md` is generated; it must be regenerated in CI and committed. The build step is small and idempotent.
- The "no skipping versions" rule means a typo in version 3 has to be corrected in version 4, not retroactively in version 3. This is the right trade-off — fix-forward, not rewrite-history.

---

## 5. Implementation

### 5.1 Files to create

| File | Purpose | LOC |
|---|---|---|
| `agents/state_migrations/__init__.py` | Exports `MIGRATIONS` and `register_migration`. | ~50 |
| `agents/state_migrations/v0_to_v1.py` | Legacy `orchestrator_state.json` → layered layout. | ~250 |
| `agents/state_migrations/v1_to_v2.py` | First real bump after the cutover (placeholder; the actual delta will be whatever the first cutover-reveals bug is). | ~30 |
| `agents/state_schemas.py` | Pydantic models for `ProjectDocument`, `ChapterDocument`, `FrameDocument`, `VideoDocument`, `RunDocument`. | ~400 |
| `web/src/lib/state_schemas.ts` | Zod schemas mirroring the Pydantic models, plus inferred TypeScript types. | ~500 |
| `docs/state_schemas.md` | Generated from both sources. | generated |
| `tools/generate_state_schemas.py` | Reads both, writes `state_schemas.md`. | ~80 |
| `tests/state/test_migrations.py` | One round-trip test per migration. | ~150 |
| `tests/state/test_schema_drift.py` | Asserts Pydantic and Zod agree. | ~80 |
| `tests/state/test_round_trip.py` | Asserts write-then-read deep-equals for the current version. | ~60 |

### 5.2 Files to modify

| File | Change |
|---|---|
| `agents/state.py` | Read every document through the migrator; write a fresh document with the current `SCHEMA_VERSION`. |
| `agents/state_migrate.py` | Renamed / absorbed into `agents/state_migrations/v0_to_v1.py`. |
| `web/src/lib/api.ts` | Add a Zod parse on every API response; surface parse errors to a toast, never silently drop. |
| `web/src/components/icons/ShowSourceIcon.tsx` | (Already in PLAN-004 registry; flagged here for cross-reference.) |

### 5.3 Verification

| Check | How |
|---|---|
| Migrations round-trip | `tests/state/test_migrations.py` — for each `Migration`, the forward-backward-forward equals the forward. |
| Schema drift | `tests/state/test_schema_drift.py` — Pydantic and Zod agree on every field's type and required-ness. |
| Round-trip | `tests/state/test_round_trip.py` — write a fixture at current version, read it back, deep-equal. |
| Failed migration recoverable | `tests/state/test_migration_failure.py` — inject a faulty migration, assert the original is preserved as `.corrupt-<ts>.json` and the reader raises `StateCorrupt`. |
| Rollback works | `tests/state/test_rollback.py` — apply the chain, rollback, assert deep-equal with the pre-migration state. |
| Decision log supersession | `tests/state/test_decision_log.py` — write two records that supersede the first, walk the chain, assert the current value is the second. |

### 5.4 Rollout

1. Land `agents/state_schemas.py` (Pydantic models) with the post-refactor layout at version 1.
2. Land `agents/state_migrations/v0_to_v1.py` (the legacy → layered migration). This is the script that `agents/state_migrate.py` becomes.
3. Land the migrator integration in `agents/state.py`: every read goes through the chain, every write stamps the current version.
4. Land `web/src/lib/state_schemas.ts` (Zod). The SPA parses every API response through Zod.
5. Land `tools/generate_state_schemas.py` and the drift test.
6. Land the rollback path. The first migration's `backward()` is `lambda d: d` (no-op) because version 1 is the initial state.
7. Land the decision-log supersession test.
8. Land `state.use_layered_state=true` in `config/settings.json` once all checks pass.

---

## 6. Open Questions

1. **Migration idempotency** — should running the same migration twice on the same document be a no-op (i.e. the migrator is `forward(from_version=N) -> to_version=N+1`, and if `doc.schema_version == N+1` already, skip)? Default: **yes**, idempotent. The migrator checks the post-migration document's `schema_version` and skips if it already matches the target.
2. **Schema documentation generation** — `state_schemas.md` is generated from both Pydantic and Zod. Which is the source of truth? Default: **Pydantic is the source of truth**; the Zod schemas are generated from the Pydantic models (we use `pydantic-to-zod` or a hand-rolled equivalent). The drift test then asserts the generated Zod matches the committed Zod.
3. **Decision log rotation** — daily rotation is in PLAN-002 §5.3. Where do rotated logs go? Default: same directory (`workspace/projects/<project>/videos/<video_id>/decision_log.<date>.jsonl.gz`); 30-day retention, then delete.
4. **Cross-document consistency** — a `video.json` references a `chapter.json` by `chapter_id`. If the chapter is deleted, what happens to the video? Default: the video is **orphaned** (the reference is preserved as a string but `chapter.exists == false`); a manual cleanup tool (`tools/orphan_videos.py`) finds and lists them. No automatic deletion.
5. **Multi-user concurrent writes** — the `fcntl`/`msvcrt` per-file locks (PLAN-003 §3) handle this on a single host. What about a remote orchestrator? Default: **single host only** for v1; multi-host is a v2 with a real lock service (etcd, Redis, Postgres advisory locks). The locks are an implementation detail of the `StateStore` accessor; swapping the lock service is a one-file change.
6. **`schema_version` for `decision_log.jsonl` records** — should each record carry its own version (so individual decisions can have their own schema bumps) or should the whole log be one version? Default: **whole-log version**, stamped in a sidecar `decision_log.<date>.jsonl.schema_version` file. Individual records don't need to carry it; rotation is the natural bump point.

---

## 7. Stage Gates

| Gate | Pass criteria |
|---|---|
| G1 — `schema_version` present on every document | `tests/state/test_schema_drift.py`; no field on a written document is unversioned. |
| G2 — Migrations round-trip | `tests/state/test_migrations.py`; every migration's forward-backward-forward equals forward. |
| G3 — Schema drift | `tests/state/test_schema_drift.py`; Pydantic and Zod agree. |
| G4 — Round-trip | `tests/state/test_round_trip.py`; write at current version, read back, deep-equal. |
| G5 — Failed migration recoverable | `tests/state/test_migration_failure.py`; the original is preserved as `.corrupt-<ts>.json`; the reader raises `StateCorrupt`. |
| G6 — Rollback works | `tests/state/test_rollback.py`; chain forward then backward, deep-equal with the pre-migration state. |
| G7 — Decision log supersession | `tests/state/test_decision_log.py`; supersession chain walks correctly. |
| G8 — Idempotent migration | `tests/state/test_migration_idempotent.py`; running the same migration twice is a no-op. |

---

## 8. References

- Flyway / Alembic / sqitch / golang-migrate — the database-migration pattern, adapted to in-tree JSON.
- Plan-003 §0, §3, §4, §7 — the concrete state layout this ADR locks down.
- ADR-001 D2 — the state refactor decision that depends on this ADR.
- ADR-002 — the analogous ADR for the UI layer; the same pattern is applied at the visual layer.
- PLAN-002 §5.3 — decision log rotation, which this ADR formalizes.
- WCAG-pattern analogue — this is the same "versioned, append-only, recoverable" pattern that successful long-lived file formats (PDF, PNG, ZIP) use internally.
