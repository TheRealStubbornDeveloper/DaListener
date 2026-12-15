# Working on DaListener

DaListener is a local FastAPI bridge and React/TypeScript dashboard for transcribing Chromium tabs and uploaded media. The normal entry point (`dalistener`, `dalistener-dashboard`, or `python -m dalistener.dashboard.server`) serves the built dashboard over loopback. `dalistener-legacy` starts the separate PySide6 desktop app.

## Setup and verification

Use Python 3.11+ and a Node.js version supported by the locked Vite release (20.19+ on Node 20, or 22.12+). From the repository root on Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]" httpx
.\.venv\Scripts\python.exe -m pytest
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

The Python suite imports SoundCard (a Windows runtime dependency) and uses FastAPI's `TestClient`; the `test` extra only declares pytest. Unit tests use temporary data directories and mock provider/model calls where needed. They do not require model downloads or real OpenAI keys. The frontend declares a Vitest script but has no checked-in frontend tests; the production build runs TypeScript checking.

For source-mode smoke testing, run `.\.venv\Scripts\python.exe -m dalistener.dashboard.server` after building the frontend. The server opens the authenticated dashboard, normally at `127.0.0.1:8765`. Use the backend-served dashboard to verify live capture and events: the Vite dev proxy targets port 8765 and does not configure WebSocket forwarding. For local model testing, install the `local-fallback` extra and prepare models from the dashboard. See `README.md` for Windows launch scripts and capture steps.

## Where to work

| Area | Files |
| --- | --- |
| HTTP routes, WebSockets, startup, and session auth | `dalistener/dashboard/server.py`, `auth.py`, `settings.py` |
| Browser capture, dashboard API client, and UI | `frontend/src/capture.ts`, `api.ts`, `types.ts`, `App.tsx` |
| Meeting lifecycle, provider routing, and events | `dalistener/dashboard/meetings.py`, `provider_mode.py`, `events.py` |
| Streaming transcription and local model management | `dalistener/dashboard/openai_realtime.py`, `local_provider.py`, `local_models.py`; shared engines in `dalistener/transcription.py` and hardware detection in `dalistener/capability.py` |
| Media upload jobs, notes/Q&A, and billing | `dalistener/dashboard/uploads.py`, `intelligence.py`, `pricing.py`, `usage.py` |
| Windows background listening and app source selection | `dalistener/dashboard/background_capture.py`, `windows_audio.py`, `desktop.py` |
| Capture Inbox persistence, routes, and review UI | `dalistener/dashboard/capture_inbox.py`, `dalistener/dashboard/capture_routes.py`, `frontend/src/CaptureWorkspace.tsx` |
| SQLite transcript revisions, notes, and exports | `dalistener/storage.py`, `models.py` |
| Legacy desktop capture | `dalistener/app.py`, `audio.py`, `session.py` |

Within each row, unqualified filenames are relative to the first file's directory unless otherwise stated.

## Behavior to preserve

- Each shared tab has its own capture handle, audio WebSocket, provider runtime, transcript, and notes/Q&A context. Key state by meeting ID and keep audio queues and fallback buffers bounded.
- Keep Chromium's native per-tab consent, the extra confirmation for unrecognized sources, and audio-only transmission. The video track requested by `getDisplayMedia()` exists to satisfy the browser API; do not transmit it or request microphone access in the dashboard.
- Keep the Windows listener opt-in and its microphone off by default. Selected apps must never fall back to mixed output. Keep the Capture Inbox local and text-only; do not send its captures to cloud providers or write raw background audio to disk.
- Respect the provider policy on each entry point: Local keeps media and transcript content on-device, Cloud does not fall back locally, and Auto can fall back to prepared local providers. Preserve the per-upload override and the active provider shown to the user.
- Keep the dashboard and managed `llama-server` loopback-only. Preserve dashboard session checks on HTTP and WebSocket paths. Keep provider credentials in the Python bridge and OS keychain or environment; never expose them in responses or frontend bundles. Use synthetic media and a separate `DALISTENER_DATA_DIR` for manual verification when appropriate.
- When changing an API payload or event, check `dalistener/dashboard/contracts.py`, its producers in the backend, and consumers in `frontend/src/api.ts`, `types.ts`, and `App.tsx`. Keep older SQLite databases readable and preserve final transcript immutability.
- Build releases locally using the root `build-*` scripts and `packaging/` definitions. macOS packages must be built on macOS. Keep generated builds, models, transcripts, databases, logs, and secrets out of Git.
