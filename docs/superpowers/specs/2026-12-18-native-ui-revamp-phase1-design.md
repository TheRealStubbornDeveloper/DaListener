# Native UI revamp — Phase 1: design foundation (2026-12-18)

## Intent

Phase 1 of the Astra-reviewed UI/UX revamp (full review: `docs/superpowers/specs/2026-12-18-astra-ux-review.md`, decisions approved by the owner as recommended). Establish the shared visual foundation in the native Slint app so later phases (floating assistant, shell/Live migration) build on one design system. Visual-only: no behavior, property, callback, or accessibility changes.

## Approved design decisions (all per Astra's recommendation)

1. Fluent-inspired branded desktop app · 2. Keep dashboard brand/hierarchy/patterns · 3. Restrained indigo accent (teal reserved for listening/success) · 4. System theme default + Light/Dark override · 5. Balanced density · 6. Collapsible sidebar (Phase 3) · 7. Platform-native typography with semantic roles · 8. Answer-first floating card (Phase 2) · 9. Auto-appear preference (Phase 2) · 10–15. Assistant content/presentation/window/privacy/customization (Phase 2) · 16. Live redesigned as complementary (Phase 3) · 17. Plain-language states (Phase 2/3) · 18. Restrained functional motion · 19. Foundation → assistant → incremental migration.

## Goals (Phase 1 scope)

- `native/src/theme.slint`: `global Theme` with Astra's 14 semantic color tokens (light/dark via `Palette.color-scheme`), 4px spacing scale, radius scale (6/8/10-12px), typography role tokens.
- `desk.slint` restyle: every hardcoded color → tokens; both themes fully correct (sidebar, hero card, nav, records list, warnings currently ignore theme); Kicker uppercase labels → sentence-case semibold headings ("WHAT TO SAY" → "Suggested answer", "RECENT SPEECH" → "Transcript", etc.); Action buttons indigo primary, 6px radius, 36-38px height; answer text default 20px (large 24px); remove hardcoded `"Segoe UI"` family (platform-native font); window sizes per spec (main 1120×760 preferred / ~760×540 min; overlay ~420×320 default).
- Listening/success states keep the teal-green token; brand selection uses indigo.

## Non-goals

- Floating assistant redesign (Phase 2), collapsible nav + Live restructure (Phase 3), Fluent System Icons (asset work, Phase 3/4), macOS-specific work, any behavior change.

## Constraints

- All `in/out property` names, `callback action(string)`, `accessible-*` attributes, focus handling, and SpeechLog logic unchanged (main.rs contract intact).
- `cargo test --locked --release` green (8 logic tests); Slint compiles; visual evidence via portable build + screenshot.

## Approach

Single `global Theme` in a new `theme.slint` imported by `desk.slint` (chosen: minimal, explicit, testable by compiler) vs Slint style-mechanism `Palette` extension (deeper refactor, rejected for Phase 1) vs per-component inline colors (status quo, rejected).