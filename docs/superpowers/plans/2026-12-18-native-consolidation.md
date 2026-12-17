# Native Consolidation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Rust native app the single shipped product of DaListener: remove the legacy PySide6 app, consolidate build scripts around native, single-source the version, clean repo hygiene, and rewrite docs native-first.

**Architecture:** Deletion + consolidation, no behavior change. The Python package stays shared; `dashboard/` becomes the documented headless capture backend; `frontend/` stays in-repo marked deprecated. Native build chain is untouched.

**Tech Stack:** Python 3.11 (pytest), PowerShell 5.1 build scripts, Rust/Slint (cargo test), WiX 5 (unchanged).

**Spec:** `docs/superpowers/specs/2026-12-17-native-consolidation-design.md`

## Global Constraints

- Preserve AGENTS.md behaviors: capture consent, loopback-only dashboard, provider policy, SQLite backward compatibility, transcript immutability.
- Native chain untouched: `build-native.ps1`, `build-msi.ps1 -Native`, `packaging/native.spec`, `dalistener/native_worker.py`, `packaging/windows/Native.wxs`.
- `frontend/` is NOT deleted (deprecated in-repo until feature ports land).
- Version single source: `pyproject.toml` (`0.3.0a2`). Artifact names in build scripts use it. WiX `.wxs` internal versions are out of scope (known limit).
- `dalistener/transcription.py` PySide6 import is guarded (`try/except ImportError`) — verified; do not touch.
- macOS script `build-release-macos.sh` untouched.

## Review Focus

- Deleting `audio.py`/`session.py` must not break `native_worker.py`, `assistant.py`, or `dashboard/` imports — pinned by full pytest run + import grep in Task 5.
- `build-msi.ps1 -Native` path must stay byte-compatible with NATIVE.md instructions — pinned by parser check + diff review in Task 2/5.
- `build-dashboard.ps1` default path must reproduce `build-release.ps1` staging (zip + top-level frontend copy); `-Offline` must reproduce `build-full-windows.ps1` package layout — pinned by side-by-side logic review in Task 2.
- Stale references to removed scripts/entries must be zero outside docs history — pinned by grep in Task 5.

---

### Task 1: Remove legacy PySide6 app

**Files:**
- Delete: `dalistener/app.py`, `dalistener/audio.py`, `dalistener/session.py`, `tests/test_audio.py`, `tests/test_session.py`
- Modify: `pyproject.toml` (remove `dalistener-legacy` script entry, remove `legacy-local` extra)

**Interfaces:**
- Consumes: nothing.
- Produces: package without legacy modules; `dalistener` entry point unchanged.

- [ ] **Step 1: Delete the five files** (`git rm`)
- [ ] **Step 2: Edit `pyproject.toml`** — remove the line `dalistener-legacy = "dalistener.app:main"` from `[project.scripts]` and the whole `legacy-local = [...]` block from `[project.optional-dependencies]`
- [ ] **Step 3: Run pytest** — `./.venv/Scripts/python.exe -m pytest -q` — Expected: all remaining tests pass (test_audio/test_session gone, no import errors elsewhere)
- [ ] **Step 4: Commit** — `refactor: remove legacy PySide6 app (superseded by native + dashboard)`

### Task 2: Consolidate dashboard build scripts, version from pyproject

**Files:**
- Create: `build-dashboard.ps1` (merge of `build-release.ps1` + `build-full-windows.ps1`)
- Delete: `build-release.ps1`, `build-full-windows.ps1`
- Modify: `build-msi.ps1` (script reference + dashboard MSI filename from pyproject; native MSI filename from `native/Cargo.toml`)

**Interfaces:**
- Consumes: version string from `pyproject.toml` `version = "..."` (currently `0.3.0a2`).
- Produces: `build-dashboard.ps1 [-Offline] [-SkipApplicationBuild] [-PreparedModels <dir>]`; default → `dist\DaListener-<ver>-windows-x64.zip`; `-Offline` → additionally `dist\DaListener-<ver>-windows-x64-full\`. `build-msi.ps1` non-native path calls `build-dashboard.ps1`.

- [ ] **Step 1: Write `build-dashboard.ps1`** — params `[switch]$Offline, [string]$PreparedModels = "$env:LOCALAPPDATA\DaListener\DaListener\Models\LocalFallback", [switch]$SkipApplicationBuild`; read `$Version` from pyproject via `Select-String -Pattern '^version = "([^"]+)"'`; app-build section = verbatim logic of `build-release.ps1` (pip install `-e ".[build,local-fallback]"`, npm install+build, pyinstaller `packaging\dalistener.spec`, zip staging incl. top-level frontend copy) with `$Version` in the archive name; when `$Offline`, append verbatim logic of `build-full-windows.ps1` (model checks, `prepare-offline-models.py`, full package staging, llama.cpp CPU runtime download + checksum, licenses, manifest, START-HERE.txt) with `$Version` in paths. Honor `-SkipApplicationBuild` by skipping the app-build section (old `build-full-windows.ps1` behavior).
- [ ] **Step 2: `git rm build-release.ps1 build-full-windows.ps1`**
- [ ] **Step 3: Update `build-msi.ps1`** — `$BuildScript` non-native branch → `.\build-dashboard.ps1`; dashboard `$Msi` name → `DaListener-$Version-windows-x64.msi` with `$Version` read from pyproject; native `$Msi` name → read version from `native/Cargo.toml` (`^version = "..."`). Native branch logic otherwise unchanged.
- [ ] **Step 4: Parser-check all three scripts** — `powershell -NoProfile -Command "$e=$null; [System.Management.Automation.Language.Parser]::ParseFile('<path>',[ref]$null,[ref]$e) | Out-Null; $e.Count"` → `0` for each of `build-dashboard.ps1`, `build-msi.ps1`, `build-native.ps1`
- [ ] **Step 5: Commit** — `build: consolidate dashboard scripts into build-dashboard.ps1, version from pyproject`

### Task 3: Repo hygiene

**Files:**
- Modify: `.gitignore` (add `buildverify/`, `.superpowers/`)
- Delete (untracked): `buildverify/`, `buildverify-py/`

- [ ] **Step 1: Append `buildverify/` and `.superpowers/` to `.gitignore`**
- [ ] **Step 2: `rm -rf buildverify buildverify-py`** (untracked junk; `buildverify-py/packagingnative-verify` is a stale verification copy)
- [ ] **Step 3: `git status --short`** → clean (no untracked noise)
- [ ] **Step 4: Commit** — `chore: ignore and remove stale verification dirs`

### Task 4: Docs rewrite (native-first)

**Files:**
- Modify: `AGENTS.md`, `README.md`

**Interfaces:**
- Consumes: Task 1–3 outcomes (no legacy, new build script names).
- Produces: docs describing native as the product.

- [ ] **Step 1: Rewrite `AGENTS.md`** — keep: setup/verification commands (pytest, npm build), "Behavior to preserve" section verbatim, contracts.py guidance. Change: intro sentence (native app is the product; dashboard server = headless capture backend; `dalistener-legacy` gone); "Where to work" table — remove legacy row, add native row (`native/src/*.rs`, `dalistener/native_worker.py`, `packaging/native.spec`, `packaging/windows/Native.wxs`, `build-native.ps1`), mark frontend row deprecated; build guidance → `build-native.ps1` / `build-msi.ps1 -Native` product, `build-dashboard.ps1` deprecated backend.
- [ ] **Step 2: Rewrite `README.md`** — flip framing: title/tagline = Windows Zoom copilot (native); lead with native install (MSI/portable) + NATIVE.md link; demote dashboard sections under a "Dashboard (deprecated UI — capture backend)" heading keeping their technical content (capture tabs, uploads, provider routing, troubleshooting); update "Build Windows packages locally" to the new script names; update "Repository layout"; keep privacy/consent, benchmarks, file locations, license sections. Remove references to `dalistener-legacy`, `legacy-local`, `build-release.ps1`, `build-full-windows.ps1`.
- [ ] **Step 3: Grep docs for stale terms** — `grep -rn "dalistener-legacy\|legacy-local\|build-release\.ps1\|build-full-windows" AGENTS.md README.md docs/NATIVE.md docs/REPLAY.md` → no hits outside historical plan/spec docs
- [ ] **Step 4: Commit** — `docs: native-first AGENTS.md and README`

### Task 5: Final verification sweep

- [ ] **Step 1: pytest** — `./.venv/Scripts/python.exe -m pytest -q` → green
- [ ] **Step 2: cargo test** — `cargo test --locked --release --manifest-path native/Cargo.toml` → green
- [ ] **Step 3: Parser-check** `build-native.ps1`, `build-msi.ps1`, `build-dashboard.ps1` → 0 errors each
- [ ] **Step 4: Stale-reference grep** — repo-wide (excluding `.venv`, `node_modules`, `target`, `docs/superpowers`): `dalistener-legacy`, `legacy-local`, `build-release.ps1`, `build-full-windows.ps1`, `from dalistener.app`, `from .app`, `from dalistener.audio`, `from .audio`, `from dalistener.session`, `from .session` → no hits
- [ ] **Step 5: Deliverable audit vs spec** — every Goals bullet has current-state evidence; fix anything missing, re-run affected checks, commit fixes