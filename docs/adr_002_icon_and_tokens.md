# ADR-002: Icon System & Design-Token Contract

**Date:** 2026-06-07
**Status:** Proposed
**Deciders:** assistant (authored), user (to ratify)
**Supersedes:** none
**Superseded by:** none
**Related:** ADR-001 (D3 — UI/UX rewrite, D5 — React 19 default), PLAN-004 §3.5–§3.6, ibelick/ui-skills skill

---

## 1. Context

The current UI in `web/` ships with two recurring problems that the audit and the user feedback both call out:

1. **Iconography is ad hoc.** The codebase mixes emoji (🎬, 🔥, ⚙), placeholder strings ("TBD", "coming soon"), and one-off inline SVGs. There is no central icon registry, no consistent hit-area, and no `aria-label` discipline.
2. **Design tokens are undeclared.** Spacing, radius, colour, and type are written as ad-hoc Tailwind utilities (or raw hex) scattered across components. The audit flagged MED-8 ("idle" overload on `STATUS`) and the recurring drift between panels, dialogs, and timeline — all symptoms of the same root cause: there is no contract that says "this is the spacing scale; use it."

The user's product brief is explicit: a **video-editor-style UI** that feels like Adobe Premiere. Premiere's UX is built on two unglamorous but load-bearing foundations:

- A **consistent icon vocabulary** (every toolbar action has a known glyph with a known size and tooltip).
- A **single design-token layer** (one source of truth for spacing, radius, colour, type, motion) that every component reads from.

We are at the start of the Web UI SPA migration (PLAN-004). Without this ADR, every component author will invent their own tokens and icons, and the codebase will regress faster than the migration can fix it.

---

## 2. Decision

We adopt a **two-layer contract**:

### 2.1 Icon system = `lucide-react`, registry-only

- **Single source:** `web/src/components/icons/index.ts` is the only file in the project that imports from `lucide-react`.
- **No emoji, anywhere, ever.** Enforced by ESLint rule (see §5).
- **No inline `<svg>`** in components, except inside `web/src/components/icons/` itself. Enforced by ESLint.
- **No `react-icons`, no `heroicons`, no `material-icons`.** Adopting more than one icon library is a known UI-entropy driver.
- Every icon is aliased with the `Icon` suffix (`Play as PlayIcon`) so that swapping to a different library later is a one-file diff.
- **Hit area: 24×24.** Glyph size: 16×16. Tooltip on hover (`Tooltip.tsx` from `primitives/`).
- Every `IconButton` **must** have `aria-label`. Enforced by ESLint rule that forbids `<IconButton>` without `aria-label` prop.

### 2.2 Design tokens = single CSS file, Tailwind-bound, ibelick-aligned

- **Single source:** `web/src/styles/tokens.css`. No other file may declare colour, spacing, radius, type, or motion variables.
- **No hex literals, no `rgb()` calls, no Tailwind raw values** (`bg-[#abc]`) in any `web/src/` file. Enforced by ESLint.
- Tokens are exposed to Tailwind via `theme.extend.{colors,spacing,borderRadius,fontSize,boxShadow}` in `tailwind.config.ts`. Every utility used in the app must be token-bound (`bg-bg-1`, `p-s-3`, `rounded-r-2`, not `bg-gray-900`, `p-3`, `rounded-lg`).
- The token set is aligned with **ibelick/ui-skills** opinionated evolving constraints. Specifically:
  - 4 px base spacing unit (not 8 px — ibelick uses 4).
  - Radius scale `{4, 8, 12, 16}` with no other values.
  - Type scale `{11, 12, 14, 16, 20, 28}` with line-heights `{1.2, 1.45}` only.
  - Three elevation levels (`e-1`, `e-2`, `e-3`) — no `shadow-xl`, `shadow-2xl`, `drop-shadow-*`.
  - Dark mode first; light mode is a v2 follow-up.
- **Motion tokens** (also from ibelick): `motion-fast=120ms`, `motion-base=200ms`, `motion-slow=320ms` with `cubic-bezier(0.16, 1, 0.3, 1)` (ease-out) as the default curve. No linear, no spring, no bounce — they are valid choices but require conscious opt-in, not default.
- **`prefers-reduced-motion`** honoured: any animation longer than `motion-fast` is replaced with a static transition when the user has reduced motion enabled.

### 2.3 ESLint enforcement

A new `web/eslint-rules/` directory ships three local rules:

| Rule | Forbidden | Reasoning |
|---|---|---|
| `no-emoji-in-ui` | Strings matching `/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u` outside `web/src/components/icons/` | User explicit no-emoji policy. |
| `icons-only-from-registry` | `import { ... } from 'lucide-react'` outside `web/src/components/icons/index.ts` | Keeps the icon library swappable. |
| `design-tokens-only` | Hex literals, `rgb(...)`, `hsl(...)`, raw Tailwind arbitrary values (`bg-[#...]`) outside `tokens.css` | Forces all styling through the token layer. |
| `icon-button-needs-label` | `<IconButton ... />` without `aria-label` prop | A11y floor. |

These rules run in CI; a PR that violates any of them is blocked.

---

## 3. Why these choices

### 3.1 lucide-react

- **MIT, tree-shakable.** Each icon is its own ESM export; unused icons are stripped at build time.
- **5,000+ glyphs**, all stroked (matches editor aesthetic; filled icons read as consumer / mobile).
- **Maintained by the lucide team**, not a side project. Lower bus factor than `react-icons` or `heroicons`.
- **First-class React API** (`<Play size={16} aria-hidden />`) — no wrapper component needed.
- **No emoji fallback inside the library** — emoji are a non-concern at the library level, but our `no-emoji-in-ui` rule guarantees we never reach for them.

Alternatives considered:

- **`react-icons`** — mega-bundle of 40+ libraries. Tree-shaking works but the API is `react-icons/fi/Play` which scatters imports across the codebase. Worse swappability.
- **`heroicons`** — only ~300 icons; would force us to inline-SVG the long tail (timeline scrubber, playhead, track resize handle).
- **`@radix-ui/react-icons`** — too small (~150 icons); same long-tail problem.
- **Custom SVG set** — defeats the "swappable in one file" property.

### 3.2 4 px base, not 8 px

- ibelick/ui-skills uses 4 px. Adopting the same base means the visual cadence matches what users will see in other ibelick-aligned projects (lower cognitive friction for cross-project contributors).
- 4 px is a finer-grained scale (`s-1=4, s-2=8, s-3=12, s-4=16, s-5=24, s-6=32, s-7=48, s-8=64`) which is what a video-editor timeline actually needs (clip heights, label offsets, ruler tick spacing all want sub-8 px steps).

### 3.3 Single CSS file, not JSON / TS / Tailwind-only

- CSS variables are readable in the browser dev tools, work in `prefers-color-scheme` and `prefers-reduced-motion` media queries, and compose with `:focus-visible` pseudo-classes. JSON / TS tokens cannot do any of those without extra plumbing.
- Tailwind utilities stay typed and discoverable, but every utility's underlying value is the CSS variable, so a brand re-skin (e.g. switching to a light theme) is a one-file change.

### 3.4 ESLint as a contract, not docs

Docs drift. Lint rules don't. Putting the contract in `web/eslint-rules/` means a new contributor cannot accidentally ship a hex literal or a stray emoji — the PR check fails before the human reviewer sees it. This is the same pattern Tailwind, Shopify Polaris, and Vercel Geist use for their own design systems.

---

## 4. Consequences

### 4.1 Positive

- **One file to change a glyph** when we need to (e.g. swap `Play` from `lucide-react` to a custom mark).
- **One file to rebrand** when (not if) the colour palette or spacing scale needs to shift.
- **Zero emoji / placeholder drift** — a known UI-entropy driver is structurally impossible.
- **A11y floor is enforced** at lint time, not at "remember to add aria-label" time.
- **Visual consistency** between the program monitor, content panel, and timeline is the same as between any two components — they read the same tokens.

### 4.2 Negative / costs

- **Three custom ESLint rules to maintain** (`no-emoji-in-ui`, `icons-only-from-registry`, `design-tokens-only`). ~120 LOC of TS each.
- **Slower to add a new icon** — must add it to the registry first, then re-export. Worth the cost; the alternative is a tree of scattered imports.
- **No emoji in commit messages or PR descriptions** — the rule is scoped to `web/src/` only, but the policy should be communicated in `CONTRIBUTING.md`.
- **Dark-only for v1** is a known limitation (light theme is a v2 follow-up). This is acceptable because the editor pattern is overwhelmingly dark-first; light mode is a stretch goal.

### 4.3 Neutral

- The token file is a single point of edit, which is a single point of breakage. The 4 px base and the radius scale are intentionally small — when (not if) we need a `r-5` (20 px), we add it to the scale, not inline.
- lucide-react upgrades may bring breaking changes (icon renames, removals). We pin a major version and re-test the icons we actually use in `verify_ui_icons.test.ts` (snapshot of the registry exports).

---

## 5. Implementation

### 5.1 Files to create

| File | Purpose | LOC |
|---|---|---|
| `web/src/styles/tokens.css` | The single source of design tokens (colour, spacing, radius, type, motion, elevation). | ~80 |
| `web/src/components/icons/index.ts` | The lucide-react re-export registry. | ~60 |
| `web/eslint-rules/no-emoji-in-ui.ts` | ESLint rule. | ~60 |
| `web/eslint-rules/icons-only-from-registry.ts` | ESLint rule. | ~50 |
| `web/eslint-rules/design-tokens-only.ts` | ESLint rule (regex-based, opts out of `tokens.css` and `tailwind.config.ts`). | ~120 |
| `web/tests/verify_ui_icons.test.ts` | Snapshot of the icon registry exports + a render test of every `IconButton` variant. | ~150 |
| `web/tests/verify_ui_contrast.test.ts` | Walks the rendered DOM, asserts every text node's contrast ratio meets 4.5:1 (text) / 3:1 (UI). | ~120 |
| `web/tests/verify_ui_a11y.test.ts` | Runs axe-core against the rendered app, asserts zero serious/critical violations. | ~80 |

### 5.2 Files to modify

| File | Change |
|---|---|
| `web/.eslintrc.cjs` | Register the three local rules. |
| `web/tailwind.config.ts` | Read tokens from `tokens.css` via `theme.extend.{colors,spacing,borderRadius,fontSize,boxShadow,transitionTimingFunction}`. Disable the default Tailwind colour palette to prevent `bg-red-500` drift. |
| `web/package.json` | Add `lucide-react` (^0.460), pin major. |

### 5.3 Verification

| Check | How |
|---|---|
| No emoji in `web/src/` | `grep -P '[\x{1F300}-\x{1FAFF}\x{2600}-\x{27BF}]' web/src/` returns 0. |
| No `lucide-react` import outside registry | `grep -r "from 'lucide-react'" web/src/ \| grep -v icons/index.ts` returns 0. |
| No hex outside `tokens.css` | `grep -rE '#[0-9A-Fa-f]{3,8}\b' web/src/ \| grep -v tokens.css` returns 0. |
| Every `IconButton` has `aria-label` | `verify_ui_a11y.test.ts` (axe rule `button-name`). |
| Icons render | `verify_ui_icons.test.ts` snapshots the registry. |
| Contrast | `verify_ui_contrast.test.ts`. |
| Reduced motion | `verify_ui_motion.test.ts` — sets `prefers-reduced-motion: reduce`, asserts no animation exceeds `motion-fast`. |

### 5.4 Rollout

1. Land `tokens.css` + `tailwind.config.ts` rewire (no behaviour change yet, just plumbing).
2. Land the icon registry + ESLint rule.
3. Replace every emoji / inline-SVG in the existing UI with a registry import. (PLAN-004 step 4.)
4. Enable the `design-tokens-only` ESLint rule (will surface every existing violation as a PR-blocking error).
5. Triage existing violations; each one is either fixed (replace with a token) or allowed (added to a narrowly-scoped `// eslint-disable-next-line` with a reason comment).
6. Enable the `no-emoji-in-ui` and `icons-only-from-registry` rules in the same PR.

---

## 6. Open Questions

1. **Icon stroke width** — default 1.5 (lucide default) or 2 (more legible on a dark timeline at 16 px)? Default: **1.5** at default size, **2** for toolbar icons ≥ 20 px.
2. **Filled vs stroked** — lucide ships both. We use stroked by default; filled is opt-in per icon (`<CheckFilled />` vs `<Check />`). Should we ship a filled variant of the most-used icons (Play, Pause, Approve, Reject) for primary actions? Default: **yes**, ship a `*Filled` variant for the 8 most-used glyphs.
3. **Motion budget** — 120/200/320 ms is fine, but does the timeline playhead need a higher-frequency `requestAnimationFrame` redraw (60 fps) outside the motion budget? Default: **yes**; rAF is not "motion" in the design-system sense, it's a continuous render loop, and the reduced-motion check should not disable it.
4. **i18n of `aria-label`** — current scope is English only. Should the registry export a `t(label)` wrapper now, or later? Default: **later** (wrap when we add a second locale; the registry interface is already `string` so it's a no-op diff).
5. **Light mode** — deferred to v2. Confirm?
6. **Animation library** — pure CSS transitions + Tailwind utilities, or framer-motion? Default: **pure CSS** for v1; framer-motion is only justified for the timeline drag-resize gesture (which uses `react-aria` + `useGesture` from `@use-gesture/react`, not framer-motion). Adding framer-motion is a v2 if we add choreographed scene transitions.

---

## 7. Stage Gates

| Gate | Pass criteria |
|---|---|
| G1 — `tokens.css` is the only colour source | `grep` for hex literals outside `tokens.css` returns 0. |
| G2 — Registry is the only lucide import | `grep` for `from 'lucide-react'` outside `components/icons/index.ts` returns 0. |
| G3 — No emoji | `grep` for emoji regex in `web/src/` returns 0. |
| G4 — `IconButton` always labelled | axe rule `button-name` reports 0 violations. |
| G5 — Contrast | 4.5:1 text / 3:1 UI; 100% pass. |
| G6 — Reduced motion honoured | `verify_ui_motion.test.ts` confirms no animation > 120 ms. |
| G7 — Icon snapshot stable | `verify_ui_icons.test.ts` matches the committed snapshot. |
| G8 — A11y | axe-core reports 0 serious / critical issues. |

---

## 8. References

- lucide-react — https://lucide.dev
- ibelick/ui-skills — opinionated UI constraints (loaded as a skill in this session).
- Adobe Spectrum / Final Cut Pro / DaVinci Resolve iconography — reference for toolbar density and stroke weight.
- WCAG 2.2 — https://www.w3.org/TR/WCAG22/ (focus-visible, contrast, reduced motion).
- PLAN-004 §3.5–§3.6 — concrete usage in the SPA migration.
- ADR-001 D3 — UI/UX rewrite mandates this contract.
