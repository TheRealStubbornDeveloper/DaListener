# DaListener Native for Windows

Run `dist\DaListenerNative\DaListener.exe` beside its `worker` directory or install `dist\DaListener-Native-0.1.1-windows-x64.msi`. The native preview has its own Start menu entry. Existing dashboard commands and data remain available. The MSI is unsigned unless Windows signing credentials are supplied to the build script.

## Start a meeting

1. Open **Home → Test performance**. The app times a bundled speech sample locally and sends a synthetic text prompt to the selected answer server. The first run may fetch the English speech assets if they are missing. No answer model or inference server is downloaded.
2. Join Zoom Workplace on Windows with computer audio. Confirm everyone agrees to transcription and the selected data processing mode. Choose **Check audio** to verify a single active Zoom playback process. Windows process loopback requires build 20348 or later.
3. Select **Start assistant**. Wait for the listening indicator. No audio is captured while models are preparing. The assistant hears Zoom playback only. It cannot identify speakers or hear your own microphone directly.
4. Read the draft transcript in **Live** or use the floating answer window. Suggestions start on finalized questions and requests. **Answer now** uses the latest finalized line. Review suggestions before speaking. **Bookmark** appends the displayed answer to local meeting notes.
5. **Pause** releases the playback capture. **End meeting** closes the worker and releases the models. Use **Meetings** to search transcripts and edit notes. Rejoin manually if Zoom changes audio processes or disconnects.

The floating window supports pinning, compact and collapsed views, answer history and larger text. **Hide to tray** keeps the assistant available. Closing the main window ends the app. The overlay is visible to anyone viewing your full desktop.

| Ctrl + Alt plus | Action |
| --- | --- |
| Space | Show or hide the answer window |
| A | Request an answer |
| P | Pause or resume |
| S / R | Shorten or regenerate |
| Left / Right | Previous or next suggestion |

Use Settings to disable all global shortcuts and restart to apply. A conflict leaves the affected shortcut unavailable.

## Processing

**Server** is the default. Zoom playback, English Moonshine recognition, question detection, history and notes run on the Windows PC. The assistant sends the detected question (up to 1,200 characters) and up to 4,000 characters of recent conversation to the configured text endpoint. The default `http://127.0.0.1:8083/v1` is a local model server; it works keyless, and an API key entered in Settings is sent as a Bearer token if provided.

**Transcript only** keeps meeting content on this PC. It shows detected questions without requesting answers. If the server cannot be reached during discovery, local transcription remains available. Check the connection in Settings and restart the meeting to retry discovery. There is no fallback to a different provider.

**Audio source** on Home decides what the assistant listens to. Zoom (auto) picks the single active Zoom audio process. The same list offers any other app that is currently playing audio, and All system audio, which captures the default output device. A selected app is captured through its own process tree, so other audio is excluded; All system audio is mixed and is only ever used when you pick it. Changing the source during a meeting switches capture immediately and keeps the transcript. When Zoom is expected but absent, Start waits for a choice instead of widening capture.

Each answer first repeats the ask in one line, then answers from the last 40 finalized lines. Earlier meetings stored in Meetings and Library are searched locally with IDF-weighted term coverage; an excerpt is used only when the question's terms are at least 90 percent covered, and the card names the score and the meeting. When neither the meeting nor the library covers the ask, the model returns ABSTAIN and the card reads "Not enough context". Live shows the current topic, refreshed every 30 seconds; without a server the topic falls back to local keywords.

In **Settings**, leave the model field blank for automatic discovery via `GET /models`. If the server lists multiple models, enter the desired ID. An explicit ID skips discovery. The adapter uses `POST /chat/completions` and accepts streaming deltas or a JSON message. **Test server with sample text** verifies a sample question and saves any supplied key in the OS keychain scoped to the selected endpoint. Use HTTPS for other network servers. Loopback HTTP is supported for local services, as is plain HTTP for the `z440` and `basalt-3090` hosts. The server URL must include its API prefix, usually `/v1`. The name list is used only on this PC to recognise questions addressed to you; it is never sent to the server.

On upgrade, previous Local and Transcript only settings stay offline. Existing Hybrid endpoints and model IDs are retained. Automatic and Cloud use the LAN default. The native assistant no longer offers off-device audio. The separate dashboard's providers and local-only Capture Inbox are unchanged.

The Rust shell starts a bundled Python worker on demand using inherited pipes. Meeting text stays in `assistant.db` under the DaListener data directory, normally `%LOCALAPPDATA%\DaListener\DaListener`. Stored text persists across restarts. No raw Zoom audio is saved. The native Inbox and Library access the separate local capture database. They cannot supply answer context. Existing browser capture, advanced capture editing, uploads, exports and background-listening configuration remain available in the dashboard.

## Build and verify

Use the project's Python virtual environment with the build extra, Rust GNU and MinGW including windres. Run from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[test,build]"
cargo test --locked --release --manifest-path native/Cargo.toml
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/test-process-audio.py
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build-native.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build-msi.ps1 -Native -UseExistingBuild
.\.venv\Scripts\python.exe scripts/benchmark-native.py --exe dist/DaListenerNative/DaListener.exe
.\.venv\Scripts\python.exe scripts/benchmark-native.py --models --worker dist/DaListenerNative/worker/DaListenerWorker.exe
```

The benchmark defaults to an isolated `build/native-check` directory. The server benchmark and replay contact the default LAN endpoint using synthetic content. To replay a synthetic question with local speech and server answers after setup, run the following. The replay substitutes only the Zoom source and frame producer. It creates a synthetic meeting in the isolated directory.

```powershell
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice.SetOutputToWaveFile((Join-Path (Resolve-Path build/native-check) 'question.wav'))
$voice.Speak('How would you design a scalable notification system?')
$voice.Dispose()
.\.venv\Scripts\python.exe scripts/smoke-native.py
```

## Benchmarks on the development PC

Windows 11 x64, 16 logical cores, 47.9 GiB RAM and GeForce RTX 3090. One release run per UI state, with a two-second warmup followed by 20 working-set samples over five seconds. CPU is relative to one logical core. Zero readings mean no measurable CPU time during that interval. Tray measurement disables shortcut registration.

| Native shell state | Mean working set | CPU | Worker processes |
| --- | ---: | ---: | ---: |
| Tray | 21.6 MiB | 0.00% | 0 |
| Home | 25.3 MiB | 0.00% | 0 |
| Home and answer window | 27.7 MiB | 0.30% | 0 |

With the LAN server, the packaged desktop measured 0.15 seconds of local speech processing per audio second and 1.75 seconds to first server output. A separate packaged worker run sampled 324.2 MiB of working set with no local LLM child process. Server-side memory is excluded.

In a synthetic question replay with the LAN service, the first answer appeared 2.72 seconds after playback ended. End-to-end time depends on the server and network. This is one replay, not a live Zoom latency measurement. The UI memory figures above were collected before switching to server answers.

## Preview limits

The native UI, tray, shortcuts, process supervision and window management use Rust. Process-loopback capture, local speech recognition, the answer adapter and SQLite operations use the bundled worker. Detection uses English text patterns, punctuation and duplicate suppression. It can miss indirect requests or trigger on rhetorical questions. The answer adapter supports OpenAI-compatible Chat Completions. Live Zoom and clean-PC installation still need verification.
