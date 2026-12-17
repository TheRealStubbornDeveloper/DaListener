# UI Revamp Phase 1 — Design Foundation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Establish Astra's approved visual design system (tokens, themes, typography, spacing) in the native Slint app, visual-only.

**Architecture:** New `native/src/theme.slint` global singleton with semantic tokens; `desk.slint` restyled to consume them. Rust side untouched.

**Tech Stack:** Slint 1.19 (locked), Rust.

**Spec:** `docs/superpowers/specs/2026-12-18-native-ui-revamp-phase1-design.md`

## Global Constraints

- No changes to property names, `callback action(string)`, `accessible-*`, focus logic, or SpeechLog behavior.
- `cargo test --locked --release --manifest-path native/Cargo.toml` → 8 passed.
- Slint compiles via `cargo build --release --manifest-path native/Cargo.toml`.
- Token values exactly per spec section 2.2-2.4 of the Astra review.

## Review Focus

- Light theme correctness: every surface that was hardcoded dark-teal must render correctly in light mode (screenshot both themes).
- Contract preservation: main.rs property/callback wiring unchanged — cargo build + existing tests prove compile-level; screenshot proves render-level.
- Answer readability: default answer text 20px, large 24px, line spacing generous.

---

### Task 1: Design foundation tokens + restyle

**Files:**
- Create: `native/src/theme.slint`
- Modify: `native/src/desk.slint` (visual bindings only)

**Interfaces:**
- Consumes: `Palette.color-scheme` from std-widgets.
- Produces: `global Theme` with color tokens (`bg`, `nav-bg`, `surface`, `elevated`, `text`, `text-secondary`, `border`, `accent`, `accent-surface`, `on-accent`, `success`, `warning`, `danger`), spacing (`sp-1`=4 … `sp-6`=24+), radii (`r-sm`=6, `r-md`=8, `r-lg`=12), type tokens (`t-title`=26/600, `t-heading`=18/600, `t-group`=15/600, `t-body`=14, `t-caption`=12/13, `t-question`=17/600, `t-answer`=20, `t-answer-large`=24).

- [ ] **Step 1: Write `theme.slint`** — `global Theme { out property <color> ...: Palette.color-scheme == ColorScheme.dark ? <dark> : <light>; ... }` with the spec's exact hex values; spacing/radius/type tokens as plain out properties.
- [ ] **Step 2: Restyle `desk.slint`** — import theme.slint; replace every hardcoded color with tokens (sidebar `#102b32`→`Theme.nav-bg`, active nav `#22514f`/`#87ecd0`→`Theme.accent-surface`/`Theme.accent`, hero `#133b40`→`Theme.surface`, primary button `#087c68`→`Theme.accent`, listening dot→`Theme.success`, warning→`Theme.warning`, records selection→`Theme.accent-surface`, borders→`Theme.border`); Kicker → sentence-case semibold (rename label texts, keep component); Action radius 6px, height 36-38px; answer TextEdit font-size `root.large ? Theme.t-answer-large : Theme.t-answer`; remove `default-font-family`; window sizes per spec.
- [ ] **Step 3: Compile check** — `cargo build --release --manifest-path native/Cargo.toml` → 0 errors.
- [ ] **Step 4: Test suite** — `cargo test --locked --release --manifest-path native/Cargo.toml` → 8 passed.
- [ ] **Step 5: Commit** — `feat(ui): design foundation — semantic tokens, themes, typography (revamp phase 1)`

### Task 2: Visual verification

- [ ] **Step 1: Build portable app** — `powershell -File build-native.ps1 -ShellOnly` (shell only; worker not needed for Home render).
- [ ] **Step 2: Launch + screenshot** — start `dist\DaListenerNative\DaListener.exe`, wait for window, capture screen (PowerShell System.Drawing), kill process. Repeat with theme forced Dark and Light if reachable via settings; at minimum System theme + one override.
- [ ] **Step 3: Review screenshots** — verify: indigo accent, correct light/dark surfaces, sentence-case headings, 20px answer area, no hardcoded teal surfaces. Fix + re-verify if wrong.
- [ ] **Step 4: Commit any fixes** (none expected if Step 3 passes).

### Task 3: Review + merge

- [ ] **Step 1: Fresh reviewer** on the branch diff (review package), Review Focus above.
- [ ] **Step 2: Fix pass** for Critical/Important; ledger minors.
- [ ] **Step 3: Merge to main locally** (no push), delete branch, clean workspace.