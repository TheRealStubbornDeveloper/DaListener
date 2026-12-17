# DaListener

**A Windows Zoom copilot** — the Rust + Slint native app listens to Zoom playback, transcribes English speech locally, detects questions, and shows suggested answers in a floating window. [Full native documentation](docs/NATIVE.md). By default, questions and recent transcript text go to `http://127.0.0.1:8083/v1` for answers; choose Transcript only for offline use.

[![Windows](https://img.shields.io/badge/Windows-11%20%7C%2010-2f81f7?logo=windows)](https://www.microsoft.com/windows)
[![OpenAI](https://img.shields.io/badge/AI-OpenAI-111827)](https://developers.openai.com/)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab?logo=python&logoColor=white)](https://www.python.org/)
[![Version](https://img.shields.io/badge/version-0.3.0a2-d29922)](https://github.com/TheRealStubbornDeveloper/DaListener)

DaListener listens to your chosen Windows audio sources, transcribes English speech locally, and lets you review what to keep. The FastAPI dashboard server remains as the headless capture backend for independent Chromium tab streams, uploads, and optional OpenAI transcription and Q&A; its React UI is deprecated and stays in-repo only until those features are ported to the native app. No browser extension is required.

## Native app (the product)

The native app is the shipped product: a lightweight Rust shell (tray, floating answer window, global shortcuts, process supervision) around a bundled Python worker that does process-loopback capture, local Moonshine transcription, question detection, grounded answers, and meeting notes. Meeting text lives in `assistant.db` under `%LOCALAPPDATA%\DaListener\DaListener`; no raw Zoom audio is saved.

- **Install:** build with `build-msi.ps1 -Native` (MSI) or `build-native.ps1` (portable `dist\DaListenerNative\`). See [docs/NATIVE.md](docs/NATIVE.md) for usage, hotkeys, processing modes, and benchmarks.
- **Processing modes:** Server (default; answers from a local OpenAI-compatible endpoint), Transcript only (meeting content stays on this PC), Auto (LAN default).
- **Audio source:** Zoom (auto), any other playing app, or All system audio — a selected app is captured through its own process tree, never mixed.

## Dashboard (deprecated UI — capture backend)

> The dashboard's React UI is deprecated. The FastAPI server behind it remains the capture backend for browser-tab capture, uploads, and exports; those features move into the native app in phases, after which the UI is removed.

### Windows Capture Inbox

1. Start `DaListener.exe` (portable build) or run `setup.bat` and `run.bat` from a source checkout. The tray icon opens a resizable, maximizable dashboard using Edge app mode if available.
2. In **Sound Sources**, choose **All apps**, **Selected apps**, **One output device**, or **Shared browser tabs**. Play audio in an app and click **Refresh apps** if it doesn't appear right away. The optional microphone is a separate source and starts off. For tab sharing, open the dashboard in the same browser as the tab you want to share; **Open in default browser** opens an authenticated dashboard there.
3. Click **Start listening**. The first start fetches the small English Moonshine model if it isn't cached. Speech opens a capture, which finishes after 90 seconds without speech, when its source disconnects, or when you select **Finish capture**. Closing the dashboard leaves system audio listening active. Use the tray to pause or quit. **Run in tray at Windows sign-in** is optional.
4. In **Inbox**, find captures by date, origin, or transcript search. Keep, trim, or discard them. In **Library**, rename, tag, group or pin kept captures, write notes, and generate a suggested summary, decisions, and action items. The local Qwen2.5-1.5B model writes an original, synthesized summary and selects supporting quotes; every citation jumps to its transcript line. Repeated recognition fragments are removed before analysis. Decisions and action items must contain an explicit human commitment, so narration and advice are not counted. Inference uses Vulkan on a supported GPU with at least 2 GiB free and falls back to CPU. The first generation downloads about 1.1 GB plus its runtime; subsequent generations use the cache. The model stops when the job finishes.

The Capture Inbox keeps transcript text and notes in local SQLite (`captures.db`), with no raw audio files or OpenAI key required. Unreviewed captures expire after seven days by default; kept captures do not expire. Trimming hides excluded transcript lines from review, search, notes, and exports. Resetting the trim restores those lines.

Per-app capture requires Windows build 20348 or later (available on Windows 11). Windows audio isolation works at the process-tree level, so use tab sharing for a single browser tab. Shared or unattributed Windows audio sessions may need the explicit mixed-output mode. Selected apps never switches to mixed system audio. On older Windows builds, **All apps** uses the default playback device as mixed audio. The listener runs up to four sources at once, including the microphone when enabled.

![DaListener dashboard](docs/screenshots/dashboard-openai-setup.png)

> [!IMPORTANT]
> Choose **Local**, **Cloud**, or **Auto** explicitly. Local mode keeps English transcription and meeting intelligence on the machine with Moonshine/faster-whisper, LFM2.5-8B-A1B, and llama.cpp. The dashboard always identifies the active provider.

### Previous alpha release status

| Area | Status |
|---|---|
| Windows 10/11 | MSI and portable ZIP built and validated locally |
| Chromium capture | Native Chrome and Edge tab sharing, including simultaneous independent tabs |
| Meeting sources | Zoom, Google Meet, Microsoft Teams, and Webex start directly |
| Media sources | YouTube, Vimeo, Twitch, and unfamiliar sites require confirmation |
| macOS 13+ | Application and universal DMG build scripts are ready; VM build/testing remains on the roadmap |

Published alpha 2 Windows MSI SHA-256 (does not apply to local rebuilds):

```text
54425acc9e6e01078cdc21be99dbf52d726bf0a7e01f1268ffcfcbb07557b09f
```

### What it does

- Captures multiple meeting or media tabs independently; overlapping streams never get mixed together.
- Uploads audio or video files from the dashboard for transcription, watched-name highlighting, summaries, and action items; watched names default to `Vlad, Vladimir` and are editable per upload.
- Recognizes common meeting sites such as Zoom, Google Meet, Teams, and Webex.
- Warns before capturing YouTube, Vimeo, Twitch, or an unfamiliar source.
- Uses `gpt-realtime-whisper` for low-latency streaming transcription.
- Saves final revisions in SQLite for recovery and writes a timestamped TXT file when capture stops.
- Detects `Vladimir` and `Vlad` with exact local matching and highlights the relevant utterance.
- Refreshes grounded summaries, decisions, action items, unfamiliar-technology explanations, and conservative reply suggestions after new finalized speech; OpenAI is preferred and prepared LFM is the fallback.
- Answers questions such as “What did Arjun just say?” using the selected stream's transcript.
- Chromium tab sharing does not request microphone access. The Windows Capture Inbox supports an optional microphone you can enable separately.
- Keeps the OpenAI API key in the Python bridge and operating-system keychain—not in dashboard JavaScript.

### Architecture

```mermaid
flowchart LR
    A["Zoom tab"] --> EA["Native shared stream A"]
    B["YouTube tab"] --> EB["Native shared stream B"]
    EA --> P["Local Python bridge"]
    EB --> P
    P --> RA["OpenAI Realtime session A"]
    P --> RB["OpenAI Realtime session B"]
    RA --> P
    RB --> P
    P --> DB["SQLite + timestamped TXT"]
    P --> AI["OpenAI Responses: notes and Q&A"]
    P --> WS["Local dashboard WebSocket"]
    WS --> UI["Website dashboard"]
```

Every captured tab attempts OpenAI first. If a stream loses quota, authentication, rate-limit capacity, model access, or its network connection, DaListener preserves a bounded 15-second audio window and switches only that tab to prepared local transcription after a five-second retry window. Streams are never merged. Local concurrency is disclosed from the hardware scan; cloud concurrency still depends on the OpenAI project tier.

### How near-real-time transcription works

The browser sends 32-bit mono PCM chunks to a dedicated local WebSocket for each selected tab. Audio never passes through React. The Python bridge routes each stream independently and keeps queues bounded so a slow provider cannot consume memory indefinitely.

| Stage | OpenAI path | Local path |
|---|---|---|
| Capture | Chromium `getDisplayMedia()` with tab audio | Same |
| Drafts | Realtime transcription deltas | Moonshine updates every 200 ms in Best mode or 300 ms in Balanced mode |
| Utterance boundary | 450 ms silence or five seconds of continuous speech | VAD, with an eight-second maximum segment in Best/Balanced mode |
| Final text | OpenAI completed event | Moonshine final, optionally refined by faster-whisper when its queue is free |
| Backpressure | Bounded async queue | Bounded worker queue per tab; measured backlog shown on the meeting card |

DaListener prioritizes live transcription over refinement and LFM inference. If Whisper is still refining one utterance, the next Moonshine final is accepted immediately instead of joining a growing finalizer queue. Local LFM is prewarmed while the 30-second notes timer runs.

Responsiveness and accuracy are disclosed separately. Draft latency is affected by CPU load, simultaneous tabs, browser scheduling, silence detection, source quality, and whether OpenAI is reachable. The meeting card reports measured local backlog; a growing value means the selected number of local tabs is too high for the current load.

#### Measured development-machine reference

These are July 2026 observations from a Ryzen 7 5700X, 32 GB RAM, and RTX 3090. They are reference measurements, not guarantees for other systems or audio.

| Measurement | Result |
|---|---|
| Local provider selection | Confirmed Local mode; no OpenAI attempt |
| First Moonshine draft from paced speech | 1.59 seconds after speech began |
| Final phrase from a five-second fixture | 1.69 seconds after the fixture ended |
| Warm local LFM notes on a saved meeting | 8.62 seconds, including failed OpenAI-first time before explicit modes were added |
| Persisted local notes validation | Summary plus five action items restored from SQLite |

Use the dashboard's current measured backlog and calibration for the authoritative forecast on the running machine.

### Provider routing and failure behavior

1. Each tab opens an independent OpenAI Realtime transcription session.
2. Recoverable OpenAI failures retain a bounded rolling audio window while DaListener retries for five seconds.
3. If local transcription is prepared, only the affected tab switches to Moonshine; it never switches back during that meeting.
4. A timeline event records the provider change and reason.
5. If local fallback is not prepared, capture reports an actionable error instead of pretending to be live.
6. Notes try OpenAI first. If that fails and LFM is ready, the same transcript is summarized locally.

Current local mode is English-only. OpenAI quota and model access belong to the configured API project; having a syntactically valid API key does not guarantee usable quota.

The dashboard provider selector is persistent:

- **Local** bypasses OpenAI for transcription, summaries, action items, Q&A, and suggested responses.
- **Cloud** uses OpenAI only and never starts local fallback.
- **Auto** attempts OpenAI first and sends failed work to prepared local providers.

### Cost and free fallback

`gpt-realtime-whisper` is currently listed at **$0.017 per audio minute**, or **$1.02 per hour for each active captured tab**. Two one-hour tabs are approximately $2.04 and four are approximately $4.08. DaListener refreshes this value from the [official model page](https://developers.openai.com/api/docs/models/gpt-realtime-whisper), timestamps it, and labels a cached price as stale when the page cannot be reached or parsed.

The dashboard records only audio duration accepted for OpenAI delivery and shows per-meeting, today, and current-month DaListener estimates. A normal project API key cannot provide organization-wide billing totals. Organization owners may add a separate Admin key to retrieve audio-transcription usage and total costs; without it, the dashboard explicitly says its numbers are DaListener estimates.

Local fallback has no OpenAI per-minute transcription charge, but it uses local disk space, RAM, CPU/GPU time, and electricity. The standard MSI prepares missing models and llama.cpp on demand with visible progress, transfer speed, cancellation, and resume support. The full offline Windows package includes the prepared English models plus both CUDA and CPU llama.cpp runtimes, so its `DaListener.exe` can run without Python, Node.js, or a first-run model download.

Local components:

- Moonshine Medium Streaming for live English drafts.
- faster-whisper `large-v3-turbo` on compatible CUDA hardware, or `small` CPU INT8 otherwise, for finalized utterances.
- `LiquidAI/LFM2.5-8B-A1B` GGUF Q4 through a managed, authenticated, loopback-only `llama-server` for grounded notes and questions. Review the [complete LFM license](https://huggingface.co/LiquidAI/LFM2.5-8B-A1B-GGUF/blob/main/LICENSE): commercial use by a legal entity with annual revenue of at least USD 10 million requires a separate Liquid AI license. This is a license summary, not legal advice. On Windows, local preparation downloads the appropriate official [llama.cpp](https://github.com/ggml-org/llama.cpp/releases) runtime and verifies its published SHA-256 digest. Set `DALISTENER_LLAMA_SERVER` only to override the managed runtime.

#### Local preparation states

| State | Meaning |
|---|---|
| `not-prepared` | No usable local transcription package exists yet |
| `preparing` | Models or runtime are downloading, extracting, or calibrating |
| `partial` | Local transcription works, but LFM intelligence is unavailable |
| `ready` | Local transcription and authenticated LFM intelligence are available |
| `error` | Preparation failed; the dashboard shows the exact reason and retains resumable downloads |

The full package includes the upstream LFM and llama.cpp license texts in `licenses/`; [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) records attribution. Multi-gigabyte generated payloads stay under ignored `dist/` and are never committed to Git.

### Install the dashboard app on Windows

The easiest option is the locally built MSI. Opening it requests administrator approval once because it installs for all users under `Program Files`. DaListener itself runs with normal user privileges.

#### Quick start with the MSI

1. Build the installer with `build-msi.ps1`, or obtain the alpha 2 MSI from the project owner.
2. Open `dist\DaListener-0.3.0a2-windows-x64.msi` and approve the installer prompt.
3. Start **DaListener** from the Windows Start menu.
4. Save an OpenAI project API key in the one-time setup panel. Optionally prepare the free local fallback and add a separate organization Admin key for account totals.
5. Select **Add audio source**, choose a Chromium tab, and enable **Share tab audio**.
6. Repeat for every simultaneous meeting or media tab. Each selection receives a separate transcript and provider session.

Use **Stop DaListener** in the dashboard or the Start-menu shortcut when finished. Starting the executable again reopens the single healthy local instance.

#### Full offline plug-and-play package

The full package is a self-contained directory because putting multi-gigabyte model weights into an MSI cabinet is unreliable and would duplicate them under `Program Files`. The currently verified payload is approximately **8.23 GB** and includes Moonshine, 1.51 GB of faster-whisper Turbo weights, LFM Q4, and both CPU/CUDA llama.cpp runtimes. Build it on this Windows machine after preparing Local mode once:

```powershell
.\build-dashboard.ps1 -Offline
```

Output:

```text
dist\DaListener-0.3.0a2-windows-x64-full\
  DaListener.exe
  START-HERE.txt
  offline-assets\
  licenses\
```

Copy that folder to a Windows 10/11 x64 machine and run `DaListener.exe`. It detects NVIDIA CUDA versus CPU automatically and uses the matching bundled llama.cpp runtime. Run `DaListener.exe --stop` or use the dashboard button to stop every capture and the local server. The standard MSI remains the smaller administrator-assisted installation and automatically downloads missing local assets after license acceptance.

The alpha installer is unsigned, so Windows can show an **Unknown publisher** warning. Verify its SHA-256 against the published value before installation.

```powershell
(Get-FileHash .\dist\DaListener-0.3.0a2-windows-x64.msi -Algorithm SHA256).Hash.ToLowerInvariant()
```

#### Run from source

For a source checkout, install Python 3.11+, Node.js 20.19+ or 22.12+, and Chrome/Edge 116+. An OpenAI API key with Realtime access is needed only for cloud features:

```powershell
git clone https://github.com/TheRealStubbornDeveloper/DaListener.git
cd DaListener
.\setup.bat
.\run.bat
```

The dashboard opens in an Edge app window when Edge is available, otherwise in the default browser. For cloud features, add an OpenAI API key under **Browser & files**; DaListener stores it in Windows Credential Manager.

Source mode serves the same production dashboard as the packaged app. After pulling frontend changes, run `npm.cmd --prefix frontend run build` or rerun `setup.bat` before starting DaListener.

#### If the dashboard does not open

`run.bat` waits for the local server to report that it is ready before the browser is opened. It also writes live startup logs to:

```text
%LOCALAPPDATA%\DaListener\Logs\dashboard.stdout.log
%LOCALAPPDATA%\DaListener\Logs\dashboard.stderr.log
```

The dashboard normally uses `127.0.0.1:8765` with a persistent local launch token. Running `run.bat` again opens the existing healthy instance instead of starting another listener. If another application owns port 8765, DaListener uses a temporary local address for that run. If startup fails, the command window prints the error and log location instead of exiting silently.

### Capture tabs without an extension

1. Open a Zoom, Meet, Teams, Webex, YouTube, or other audio tab.
2. In DaListener, select **Add audio source**.
3. In Chromium's native dialog, choose **Chrome Tab** or **Edge Tab** rather than an entire screen or window.
4. Enable **Share tab audio**, then select **Share**.
5. Repeat from **Add audio source** for every simultaneous meeting.
6. Stop a stream from its DaListener meeting card or Chromium's sharing indicator.

Chromium requires a fresh user confirmation for every selected source and intentionally prevents silent tab capture. DaListener requests a tiny low-frame-rate video track only because browsers require video when requesting display audio; it processes and transmits only the audio track. Non-meeting sources receive an explicit confirmation before their audio is sent onward.

Chromium sometimes exposes the selected tab title and sometimes returns only an opaque `web-contents-media-stream://…` identifier. DaListener uses an exposed title when available and otherwise asks for a display name after selection. If two captures have the same display name, the later one receives a short random suffix such as `Daily stand-up · a4f2`.

An API key can be stored correctly while its API project has no usable quota. If capture reports `OpenAI API quota is unavailable`, add API billing or credits to that project and retry.

### Meeting intelligence

- The first finalized utterance schedules a notes refresh for 30 seconds later.
- LFM begins warming during that countdown so model startup does not get added after the timer.
- Additional utterances within the same window are included in the pending summary.
- **Generate now** requests an immediate refresh.
- Summaries, key points, decisions, action items, technology explanations, and conservative response suggestions are stored in SQLite and restored after reload.
- Suggested responses are emitted only when `Vladimir` or `Vlad` is directly addressed and transcript evidence is sufficient.
- Questions are grounded in the selected meeting only; concurrent tabs never share retrieval context.

### Uploaded audio and video

The **Upload audio or video** panel accepts a local media file, a comma-separated watched-name list, and an explicit Local/Cloud/Auto provider choice. Its selector inherits the global dashboard provider mode, while still allowing a deliberate per-file override. PyAV decodes the audio track inside the packaged app, so users do not install FFmpeg separately. Processing runs as a background job: finalized phrases stream into the page over the dashboard WebSocket, a progress bar tracks transcription and summarization, and the upload button does not hold a long HTTP request open. Local file jobs prefer faster-whisper Turbo on compatible NVIDIA CUDA hardware and fall back to CPU Moonshine streaming; LFM produces the final grounded notes. Cloud jobs split long media into chunks.

### Troubleshooting

| Symptom | Check |
|---|---|
| `Could not connect the shared tab` | Close old dashboard tabs, run `run.bat` again, and use the newly opened authenticated tab |
| Picker returns no audio | Select **Chrome Tab** or **Edge Tab** and enable **Share tab audio**; window/screen sharing may omit tab audio |
| OpenAI quota unavailable | Add billing/credits to the API project or finish preparing local fallback |
| Local transcription feels delayed | Read the measured backlog on the meeting card; stop extra local tabs or reduce other CPU-heavy work |
| Summary remains empty | Confirm finalized transcript exists and the local card says `ready`, then select **Generate now** |
| Local card says `partial` | Select **Finish local intelligence setup** to download the managed llama.cpp runtime |
| LFM startup fails | Inspect `%LOCALAPPDATA%\DaListener\DaListener\Models\LocalFallback\llama-server.log` |
| Dashboard refuses an old launch URL | Run `run.bat`; it uses the persistent current launch token and reopens the healthy instance |
| Startup fails | Inspect `%LOCALAPPDATA%\DaListener\Logs\dashboard.stderr.log` and `dashboard.stdout.log` |

## Development

Backend and production dashboard:

```powershell
.venv\Scripts\Activate.ps1
npm.cmd --prefix frontend run build
python -m dalistener.dashboard.server
```

Frontend hot reload (run the backend separately):

```powershell
npm.cmd --prefix frontend run dev
```

Tests:

```powershell
python -m pytest
cargo test --locked --release --manifest-path native/Cargo.toml
npm.cmd --prefix frontend run build
```

Set `OPENAI_API_KEY` to use an environment variable instead of the OS keychain. The service reads `DALISTENER_TRANSCRIPTION_MODEL`, `DALISTENER_REALTIME_MODEL`, and `DALISTENER_INTELLIGENCE_MODEL` for model overrides.

### Main API endpoints

All application endpoints require the authenticated local dashboard session.

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/bootstrap` | Meetings, provider state, pricing, usage, capability, and browser-audio session token |
| `WS /api/v1/browser/audio` | One authenticated PCM stream per selected Chromium tab |
| `WS /api/v1/events` | Transcript, meeting, preparation, notes, and status events |
| `GET /api/v1/pricing` | Cached or refreshed OpenAI transcription price |
| `GET /api/v1/usage` | Per-meeting, daily, and monthly DaListener estimates |
| `GET /api/v1/capability` | Local hardware, runtime, calibration, and recommended concurrency |
| `POST /api/v1/local-model/prepare` | Resume local model/runtime preparation after license acceptance |
| `GET /api/v1/meetings/{id}/transcript` | Stored revisions for one meeting |
| `GET /api/v1/meetings/{id}/notes` | Last persisted meeting-intelligence result |
| `POST /api/v1/meetings/{id}/summarize` | Generate grounded notes immediately |
| `POST /api/v1/meetings/{id}/ask` | Ask a transcript-grounded question |

### Repository layout

```text
native/                 Rust + Slint native app shell (the product)
dalistener/             Python package: native worker, capture, transcription, storage, capability
dalistener/dashboard/   Capture backend: browser routing, providers, billing, notes, local runtime
frontend/               Deprecated React/Vite dashboard UI (kept until feature ports land)
packaging/              PyInstaller and WiX packaging definitions
scripts/                Source launch helpers, native smoke and benchmark tools
tests/                  Backend, billing, fallback, authentication, and persistence tests
docs/                   NATIVE.md, benchmarks, screenshots, plans and specs
dist/                   Local build output; not the source of truth
```

## Build Windows packages locally

No GitHub-hosted runner is required. The product (native app) builds with:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build-native.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build-msi.ps1 -Native
```

The deprecated dashboard backend builds with `build-dashboard.ps1` (portable zip; add `-Offline` for the full package with bundled models). Its MSI build also downloads the official .NET 8 SDK into `build\tools`, installs WiX 5 locally, and writes an SHA-256 checksum:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build-msi.ps1
```

Outputs:

```text
dist\
|-- DaListenerNative\            (native portable)
|-- DaListener-Native-0.1.1-windows-x64.msi
|-- DaListener\                  (dashboard PyInstaller output)
|-- DaListener-0.3.0a2-windows-x64.zip
|-- DaListener-0.3.0a2-windows-x64.msi
`-- DaListener-0.3.0a2-windows-x64.msi.sha256
```

Beta packages are unsigned by default. To sign locally, install `signtool.exe` and set `DALISTENER_WINDOWS_SIGN_PFX` and `DALISTENER_WINDOWS_SIGN_PASSWORD` before running the MSI build.

The build is intentionally local: it does not create or require a GitHub Actions workflow. Upload the MSI, ZIP, and checksum to a GitHub Release manually when a public prerelease is desired.

## Build macOS in the future VM

The macOS path packages the deprecated dashboard backend only; the native app is Windows-only. The application code, Finder integration, OS keychain storage, universal PyInstaller specification, DMG creation, architecture checks, signing, and optional notarization hooks are included. The DMG must be built and tested on macOS; PyInstaller cannot cross-compile it from Windows.

On a locally controlled macOS 13+ VM with Python 3.11+, Node.js 20+, and Xcode command-line tools:

```bash
chmod +x ./build-release-macos.sh
./build-release-macos.sh
```

The script builds `dist/DaListener.app` and `dist/DaListener-0.3.0-alpha.2-macos-universal.dmg`, verifies both Apple Silicon and Intel slices, and writes a checksum. It uses ad-hoc signing unless `APPLE_CODESIGN_IDENTITY` is set. Set the `APPLE_NOTARY_*` variables to notarize with an App Store Connect key.

## File locations

| Item | Windows | macOS / source |
|---|---|---|
| Native portable executable | `dist\DaListenerNative\DaListener.exe` | — |
| Native MSI | `dist\DaListener-Native-0.1.1-windows-x64.msi` | — |
| Native assistant database | `%LOCALAPPDATA%\DaListener\DaListener\assistant.db` | — |
| Dashboard portable executable | `dist\DaListener\DaListener.exe` | — |
| Dashboard MSI / DMG | `dist\DaListener-0.3.0a2-windows-x64.msi` | `dist/DaListener-0.3.0-alpha.2-macos-universal.dmg` |
| Timestamped transcripts | `%LOCALAPPDATA%\DaListener\DaListener\Transcripts` | `~/Library/Application Support/DaListener/Transcripts` |
| Recovery database | `%LOCALAPPDATA%\DaListener\DaListener\sessions.db` | `~/Library/Application Support/DaListener/sessions.db` |
| Local fallback models and calibration | `%LOCALAPPDATA%\DaListener\DaListener\Models\LocalFallback` | `~/Library/Application Support/DaListener/Models/LocalFallback` |
| Dashboard launch authentication | `%LOCALAPPDATA%\DaListener\DaListener\dashboard-auth.json` | `~/Library/Application Support/DaListener/dashboard-auth.json` |
| Startup logs | `%LOCALAPPDATA%\DaListener\Logs` | Terminal output |
| OpenAI API key | Windows Credential Manager | macOS Keychain or `OPENAI_API_KEY` |
| OpenAI Admin key (optional) | Windows Credential Manager | macOS Keychain or `OPENAI_ADMIN_KEY` |

## Privacy and consent

Raw audio is kept only in bounded memory while relayed to the active provider and is not written to disk. OpenAI-mode audio and transcript context are sent to OpenAI; local-mode processing stays on the computer. Final transcript text and generated notes are sensitive data. Notify participants, follow applicable recording and consent laws, protect the local account, and configure appropriate OpenAI data controls.

The bridge and managed LFM server listen only on `127.0.0.1`. Dashboard APIs require an HttpOnly session cookie. Browser-audio WebSockets use a random in-memory token returned only by the authenticated bootstrap response. The LFM endpoint has its own random bearer token, and secrets are never written into dashboard JavaScript bundles. The native app saves no raw Zoom audio; meeting text stays in the local `assistant.db`.

## Roadmap

- Port uploads, exports, and browser-capture pairing into the native app, then remove the deprecated React dashboard UI.
- Build and test the universal macOS application and DMG inside the locally controlled macOS VM.
- Keep release builds on developer machines and that VM. Completed MSI, DMG, and checksum files can be uploaded to GitHub Releases manually; DaListener will not depend on paid GitHub-hosted runners.
- Add production Windows signing and Apple Developer ID notarization credentials when distribution is ready.

## Current boundaries

- Windows Capture Inbox supports playback apps, an explicit output device, and an optional microphone. Browser-tab capture remains independent. The inbox does not identify individual speakers.
- A user must approve every tab through Chromium's native sharing dialog; browsers do not permit silent capture.
- Speaker names are preserved only when spoken or supplied in transcript text; tab audio does not expose Zoom participant metadata.
- Email notifications need a separately configured mail provider and are not enabled in this alpha.
- The Windows MSI is locally validated but unsigned; the macOS package remains unverified until it is built in the VM.

## License

No open-source license has been selected. The source is all-rights-reserved.