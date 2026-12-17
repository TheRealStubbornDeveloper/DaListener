# DaListener native UI revamp — phase 3 design (main window)

Source of truth: `2026-12-18-astra-ux-review.md` §1.3 (1, 2, 3, 4, 6, 7, 8), §1.4, §1.5.
Phase 1 delivered the design foundation (tokens, themes, typography). Phase 2 delivered the
answer-first floating assistant. Phase 3 applies the same system to the main window.

## Decisions (Astra's choices, adopted)

- **D16 Sidebar (§2, §1.5):** theme-aware pane (already tokenized), grouped navigation —
  Home/Live, a HISTORY group (Meetings/Inbox/Library), Settings pinned to the bottom.
  Live shows a live dot + elapsed time; Inbox shows a count badge. Footer identifies the
  captured source while live, not the provider.
- **D17 Home (§3):** the promotional hero becomes an operational readiness panel:
  source-aware status line, audio source selector, primary start action, one-line consent,
  and two disclosures — "What leaves this PC" (destination text; endpoint URL lives in
  Settings only) and "Diagnostics" (hardware, metrics, Test performance).
- **D18 Live (§4):** the answer stays a read-only TextEdit (copy path) but is restyled as a
  reading surface (no border, transparent background, generous type). The four bottom
  panels become one exclusive auxiliary view selected by a toggle row
  (Transcript / Context / Summary / Topics), default Transcript. Toolbar buttons become
  the shared `Action` component (§1 consistency).
- **D19 History pages (§6):** each page gets a purpose line and page-specific empty-state
  copy; "recordings" is retired (meetings / captures / transcripts per page).
- **D20 Settings (§7):** the page scrolls (ScrollView); groups are Answers, Answer server,
  Appearance, Shortcuts, About (credits move here, away from Save).
- **D21 Capture consistency (§8):** no Zoom-assuming strings unless the Zoom source is
  actually selected; source, state and destination are three separate, visible facts
  (Home readiness shows all three).

## Out of scope (later phases / macOS)

Icon family, macOS packaging, Uploads/Exports/Browser destinations, first-run onboarding
flow (D9) beyond the readiness panel.

## Behavior to preserve

- All existing actions and worker contracts unchanged; new properties are additive with
  defaults (`elapsed-text`, `inbox-count`, `aux`).
- Reading lock, capture exclusion, theme handling from phase 2 untouched.