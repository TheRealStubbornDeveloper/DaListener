# Native UI revamp — Phase 2: floating assistant (2026-12-18)

## Intent

Phase 2 of the approved revamp (Astra review §4, decisions 8-15): make the floating assistant the flagship — an answer-first reading card with distinct presentations and states, reading protection, and privacy controls. Builds on the phase 1 token foundation.

## Approved decisions in scope

8-B answer-first floating card · 9-D auto-appear preference (existing behavior kept; first-run explanation text added) · 10-B question+answer with progressive disclosure · 11-B distinct hierarchies per presentation · 12-C auto-advance with reading lock + new-answer indicator · 13-C configurable always-on-top utility window (pin exists; position/size persistence exists) · 14-C explicit privacy controls + capture exclusion where supported · 15-C curated assistant appearance (theme override + opacity added; text size/density exist).

## Scope

- **`component Assistant`** in `desk.slint`: dedicated overlay presentation (status header, question 15-16 semibold, answer 20px on opaque surface, evidence line, footer ‹ n/n › + Copy/Shorten/Save + more). States: waiting / generating / ready / tentative (gap) / insufficient (abstain) / transcript-only. Presentations: standard / compact / collapsed per §4.3.
- **Reading lock**: `new-answers` count when the user is behind the latest; indicator + jump-to-latest. Data-level lock already exists in `Cards`.
- **Worker**: `abstain` flag on the answer event (parse() returns it; meta carries it) so the UI can render "Not enough context" instead of a disguised clarifying answer.
- **Capture exclusion**: `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` toggle (windows.rs), persisted, exposed in the assistant more-menu and Settings; guidance text per §4.6 (no invisibility promises).
- **Appearance**: assistant theme override + opacity in Settings → Appearance (overlay-only).
- **Sizes**: overlay 420 wide; standard 320 / compact 220 / collapsed 68 min; overlay.json clamps updated.

## Non-goals

- Main-window Live restructure and session toolbar (phase 3), master-detail Meetings/Inbox/Library (phase 3), icon family (phase 3/4), macOS work.

## Constraints

- Property/callback contract with main.rs preserved except additive properties/actions.
- pytest + cargo test green; `--snapshots` harness extended to cover insufficient + compact overlay states; visual review of captures.

## Rulings

- Abstain currently disguised as a clarifying answer by the worker; adding the flag is a cross-layer addition (worker + UI), not a behavior regression — the clarifying text remains as the answer body.
- "Ask a clarifying question" in the insufficient state opens the main window's Live page for typing (overlay has no input); hidden in Transcript-only mode.