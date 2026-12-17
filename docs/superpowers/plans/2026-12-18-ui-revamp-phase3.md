# Phase 3 plan — main-window revamp

Design: `specs/2026-12-18-native-ui-revamp-phase3-design.md` (D16–D21).

## Tasks

1. **Backend (native/src/main.rs)**
   - Add `elapsed-text` and `inbox-count` Desk properties (defaults "" / 0).
   - Record live start Instant on the live=true/false transitions; a 1s UI-thread
     `slint::Timer` refreshes `elapsed-text` ("mm:ss" / "h:mm:ss") while live.
   - Query `{"cmd":"history","page":"Inbox","query":"","offset":0}` at startup and after
     "keep"; set `inbox-count` from the list event when that query is in flight
     (tag the request with a marker field the event echoes, or track pending flag).
2. **Sidebar (desk.slint Desk nav block)** — HISTORY kicker between Live and Meetings;
   Live row shows elapsed when live; Inbox row shows count badge when > 0; Settings moved
   below the spacer; footer second line shows source label while live.
3. **Home** — readiness panel per D17: status line source-aware ("Zoom audio detected"
   only when `root.zoom`), consent line, disclosures for destination + diagnostics.
4. **Live** — answer TextEdit restyled (border 0, transparent bg); aux toggle row with
   exclusive `aux` property; toolbar Buttons → Action.
5. **History pages** — purpose line + per-page empty-state copy; retire "recordings".
6. **Settings** — ScrollView wrapper; About kicker with credits; Save row outside scroll.
7. **SpeechLog placeholder** — "Zoom audio only" only when `root.zoom`, else
   "No captured audio yet".

## Verification

- `cargo build --release --manifest-path native/Cargo.toml`
- `cargo test --locked --release --manifest-path native/Cargo.toml`
- Snapshot harness (`--measure --snapshots`) with synthetic events incl. live+elapsed and
  inbox count; review Home/Live/Settings/Inbox PNGs.
- `.venv` pytest untouched (no Python changes expected).