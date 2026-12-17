# DaListener native consolidation — design (2026-12-17)

## Intent

Ship DaListener as one product: the Rust native Windows Zoom copilot. Today the repo reads as two (effectively three) competing builds — native (Rust+Slint), dashboard (FastAPI+React), legacy (PySide6) — with five root build scripts and no map of which builds what. Consolidate the repo around native so future work lands on one product, and set up a clean base for porting the remaining dashboard features (uploads, exports, browser-capture pairing) into the native UI in phases.

## Goals

- Native app is the only shipped UI.
- Remove the legacy PySide6 app: `dalistener/app.py`, `audio.py`, `session.py`, their tests, the `dalistener-legacy` entry point, the `legacy-local` extra.
- Version single-sourced from `pyproject.toml`; build scripts stop hardcoding it.
- Root build scripts consolidated into a documented, native-first chain.
- `.gitignore` covers `buildverify/`, `buildverify-py/`, `.superpowers/`.
- `AGENTS.md` and `README.md` rewritten: native as the product; dashboard server documented as the headless capture backend; React UI marked deprecated in-repo until its features are ported.

## Non-goals

- Porting uploads/exports/browser-capture UI into Slint (next phase, feature by feature).
- Deleting `frontend/` (cleanup after the ports land).
- Changing native app behavior or features.
- macOS packaging — `build-release-macos.sh` untouched.

## Constraints

- Preserve AGENTS.md behaviors: capture consent, loopback-only dashboard, provider policy, SQLite backward compatibility, transcript immutability.
- `pytest` and `cargo test --locked --release` green after removals.
- Native chain untouched: `build-native.ps1`, `build-msi.ps1 -Native`, `packaging/native.spec`, `native_worker.py`, `Native.wxs`.
- `dalistener/transcription.py` mentions PySide6 — verify the import is guarded/optional before dropping the `legacy-local` extra (shared engine; the `local-fallback` extra does not declare PySide6).

## Approaches

- **A. Full combine now** — port every missing UI into Slint, delete React. Rejected for this pass: large rewrite, risk of shipping broken mid-port.
- **B. Consolidate repo now, port features in phases** — chosen. Every step shippable; React UI lingers as deprecated until ported.
- **C. Native-only, delete dashboard** — rejected: loses browser capture, uploads, exports.

## How (proposals, vetoable)

- **Removals:** `app.py`, `audio.py`, `session.py`, `tests/test_audio.py`, `tests/test_session.py`, `dalistener-legacy` script, `legacy-local` extra.
- **Entry points:** keep `dalistener`; drop the duplicate `dalistener-dashboard` alias (docs updated).
- **Build chain after:** `build-native.ps1` (portable product), `build-msi.ps1` (MSI, native default), one dashboard script merging `build-release.ps1` + `build-full-windows.ps1` (deprecated backend packaging, `-Offline` switch for bundled models), `build-release-macos.sh` untouched.
- **Version:** scripts read it from `pyproject.toml`.
- **Docs:** AGENTS.md rewritten native-first; README product framing flipped; NATIVE.md unchanged.
- **Gitignore:** add `buildverify/`, `.superpowers/`.

## Open for the plan

- Exact merge of the two dashboard build scripts (read both fully first).
- Confirm the PySide6 import in `transcription.py` is guarded.
- Check `run.bat`, `setup.bat`, `scripts/start-windows.ps1` for legacy entry references.