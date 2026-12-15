# Audio source selection for the native assistant

Date: 2026-12-16
Status: awaiting approval

## Intent

The native app auto-selects the one active Zoom process and refuses to start otherwise. The user wants Zoom to stay the default, but to be able to redirect capture to another process, or to all system audio, and to do that while a meeting is already running. Why: the assistant should work for Meet/Discord/browser calls without pretending they are Zoom, and a user who realizes mid-call that the wrong app owns the audio should not lose the transcript.

## Decisions from the conversation

- **Live switching.** A source change mid-meeting reconnects audio without restarting the engine, session, or transcript.
- **Hold and ask.** When Start is pressed with Zoom (auto) and no Zoom audio process exists, the app shows the source row and waits for a choice. It never silently widens capture to the whole device.
- Zoom remains the out-of-box default; the last explicit choice is remembered.

## Approaches considered

1. **Choose at start only.** Source row on Home, Stop/Start to change. Smallest change, matches today's "Start again to reconnect" path. Rejected by the user: they want a mid-meeting redirect.
2. **Live switch through a worker command (chosen).** The capture loop owns a mutable target; a `source` command swaps it, closes the old stream, opens the new one, and keeps the engine and store row. Moderate change in one function plus UI plumbing, and it reuses the audio readers that exist today (`capture_process`, `_device_reader`'s loopback path).
3. **Reuse the dashboard's `ListeningSettings` modes.** The dashboard already models `all`/`apps`/`output`/browser with retention and a capture inbox. Rejected: the native assistant is one meeting with one engine and one answer card; importing the listener's multi-source, retention, and discovery semantics would rewrite the meeting lifecycle for no user-visible gain.

## Design

### Source model

Persisted in `native.json` as `source` and passed through the existing options JSON:

```json
{"kind": "auto"}
{"kind": "app", "id": "0a1b…", "pid": 4120, "name": "Chrome"}
{"kind": "system"}
```

- `auto` resolves to the active Zoom process (`selected_zoom()`); if several or none, hold and ask.
- `app` resolves by `id` and `pid` against `app_sources()`; process loopback includes the process tree only, so a picked app never mixes in other audio.
- `system` captures the default output device loopback (everything played on the PC) through the same device path the dashboard listener uses.

### Worker

- New module-level helpers in `dalistener/native_worker.py`:
  - `scan_sources()` → `[{kind, id, name, pid, active}]`, with a leading `{"kind": "auto", "name": "Zoom (auto)"}` and a trailing `{"kind": "system", "name": "All system audio"}`.
  - `resolve_source(source)` → `(label, reader)` where reader is `capture_process(app, …)` or the device loopback reader; `None` for `auto` with no Zoom.
- `Meeting` keeps `self.source` (dict) and `self.source_lock`. A new `{"cmd": "source", "source": {...}}` command validates through `resolve_source` and replaces `self.source`.
- `Meeting.run()` no longer exits when Zoom is absent: with `auto` unresolved it emits `sources` plus status "No Zoom audio found. Choose an audio source." and waits; a valid `start`/`source` command begins capture.
- `Meeting.capture()` becomes a loop over the current target instead of a fixed `source` parameter:
  - resolve target; if it changed, stop and join the old `SoundSource`, open the new one, emit `live` with the new label;
  - `sequence` and the engine keep running; the store row is not restarted;
  - if a resolved `app` target disappears it is not swapped silently: capture stops and status reports the app closed, with the row still offering choices;
  - pressure and drop warnings unchanged.
- Store: add `source_name` to `EDITABLE_FIELDS` and update the capture row on each switch, so history names the audio that was actually captured.

### UI

Home page, above the Start button:

```
AUDIO SOURCE
[ Zoom (auto)                          ▾ ]   Listening · Zoom
  Zoom (auto)
  Zoom
  Chrome — Meet
  Spotify
  All system audio  (everything on this device)
```

- The row replaces "Check audio": opening it emits `scan` and renders the `sources` event; the current choice is shown with its label.
- Changing the choice sends `source`; while live the row stays enabled and the status line confirms the switch ("Listening to Chrome — Meet").
- The Home card copy drops "Only Zoom playback will be captured" for the chosen label.
- Settings keeps its existing fields; no second source control there.

### Rust shell

- `desk.slint`: `in-out property <[string]> sources`, `in-out property <int> source-index`, `in-out property <string> source-label`; a `ComboBox`-style row using the same Action styling as the rest of Home.
- `main.rs`: `options()` includes `"source": source[source_index]`; `load()` restores it (default `auto`); new `sources` event fills the model with `{label, json}` pairs kept in `App`; selection sends `{"cmd": "source", "source": …}`.

### Invariants to preserve

- A selected app is captured in isolation; "All system audio" is only ever active when the user picked it.
- No microphone capture; the native app still transmits no audio off-device except to the local worker.
- Transcript-only mode keeps working with any source; the answer path is untouched.
- The dashboard's listen modes and Capture Inbox are unchanged.

## Non-goals

- Microphone or mic+system mixing.
- Multi-app capture in the native assistant (the dashboard listener keeps that).
- Per-device output selection in the native UI (default output only for now).

## Tests

- Python: resolve `auto` with 0, 1, 2 Zoom processes; switch target mid-capture and assert the engine keeps one session and the old reader is stopped; `source` command rejection for an unknown app; `source_name` update.
- Rust: options round-trip for `source` (default `auto`, explicit app).
- Manual: start with Zoom, switch to Chrome, switch to all-system, close the picked app, restart and confirm the remembered choice.

## Open items left to the builder

- Exact Slint layout for the row (reuse the ComboBox in Settings or a small popup list).
- Whether `sources` refreshes on a timer while the picker is open or only on open.
