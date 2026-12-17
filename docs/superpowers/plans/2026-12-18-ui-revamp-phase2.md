# UI Revamp Phase 2 — Floating Assistant Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Answer-first floating assistant with distinct states/presentations, reading lock, capture exclusion, and curated appearance controls.

**Architecture:** New `component Assistant` in desk.slint replaces the overlay branch of `Desk`; main.rs wires additive state; windows.rs adds display-affinity; worker adds an abstain flag.

**Tech Stack:** Slint 1.19, Rust, Python worker.

**Spec:** `docs/superpowers/specs/2026-12-18-native-ui-revamp-phase2-design.md`

## Global Constraints

- Additive properties/actions only; existing contract preserved.
- pytest + `cargo test --locked --release` green.
- Visual evidence: `--snapshots` captures (standard, insufficient, compact) reviewed before merge.

## Review Focus

- Reading lock: navigating to an older answer must not be overwritten by new answers; indicator counts correctly.
- State precedence: transcript-only hides answer controls; insufficient hides the answer body; generating shows no stale answer.
- Capture exclusion never makes the window invisible on screen (affinity only affects capture).
- Overlay min sizes never clip controls (phase 1 lesson).

---

### Task 1: Worker abstain flag

**Files:** Modify `dalistener/native_worker.py` (parse returns abstain; meta carries it), tests if they pin parse's tuple.

- [ ] **Step 1:** Update `Replies.parse` to return `(ask, text, abstain)`; set `meta["abstain"]` before the final emit; update call sites/tests.
- [ ] **Step 2:** `pytest -q` green.
- [ ] **Step 3:** Commit `feat(worker): abstain flag on answer events`.

### Task 2: Assistant component + states

**Files:** Modify `native/src/desk.slint`.

- [ ] **Step 1:** Add `component Assistant` (header/status, question, answer zone, evidence, footer nav+actions, more menu with capture-exclusion toggle + guidance text); state branches waiting/generating/ready/tentative/insufficient/transcript-only; presentations standard/compact/collapsed per §4.3.
- [ ] **Step 2:** Desk overlay branch renders Assistant; Live workspace block becomes main-only; new additive properties (`new-answers`, `insufficient`, `abstain-clarify` action, `capture-excluded`, `overlay-theme`, `overlay-opacity`).
- [ ] **Step 3:** `cargo build --release` clean.
- [ ] **Step 4:** Commit `feat(ui): answer-first assistant component with states and presentations`.

### Task 3: main.rs + windows.rs wiring

**Files:** Modify `native/src/main.rs`, `native/src/windows.rs`.

- [ ] **Step 1:** windows.rs `set_capture_excluded(hwnd, bool)` via SetWindowDisplayAffinity; apply on pop show + toggle.
- [ ] **Step 2:** main.rs: `new-answers` in sync(); `latest` action; abstain → `insufficient` property; overlay sizes/clamps per spec; overlay theme/opacity sync + persist; capture-exclude action + persist; "clarify" action opens Live.
- [ ] **Step 3:** Extend `--snapshots`: insufficient state + compact overlay captures.
- [ ] **Step 4:** `cargo test` green; commit `feat(ui): assistant wiring — reading lock, capture exclusion, appearance`.

### Task 4: Verify + review + merge

- [ ] **Step 1:** pytest + cargo test; run `--snapshots`; review captures (standard/insufficient/compact).
- [ ] **Step 2:** Fresh reviewer; fix Critical/Important; merge to main locally; delete branch.