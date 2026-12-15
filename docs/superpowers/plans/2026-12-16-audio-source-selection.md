# Audio Source Selection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the native assistant auto-select Zoom, switch capture to another process or the whole system output mid-meeting, and never widen capture without an explicit choice.

**Architecture:** One meeting keeps one engine and one capture loop; the loop owns a mutable source target resolved by `resolve_source`. A `source` worker command replaces the target, closes the old `SoundSource`, opens the new one, and keeps the transcript running. The Qt-free `daListener` dashboard's device loopback reader is reused for global capture.

**Tech Stack:** Python 3.12 asyncio worker (SoundCard/WASAPI), Slint 1.x + Rust shell, pytest, cargo test.

**Spec:** `docs/superpowers/specs/2026-12-16-audio-source-selection-design.md`

## Global Constraints

- Source JSON is exactly `{"kind": "auto"}`, `{"kind": "app", "id": str, "pid": int, "name": str}` or `{"kind": "system"}`; `auto` resolves only when exactly one active Zoom process exists.
- A selected app is captured through process loopback (its tree only); global means the default output loopback. No microphone capture anywhere in this change.
- `native.json` keeps the last explicit choice under `"source"`; default is `{"kind": "auto"}`.
- Home copy must not claim Zoom-only capture anymore.
- Do not commit: the worktree already carries uncommitted, verified changes from earlier work; leave `git` alone.
- Run Python gates with `.\.venv\Scripts\python.exe -m pytest tests/test_native.py tests/test_dashboard.py -q`; Rust gates with `cargo test --locked --release --manifest-path native/Cargo.toml` and `cargo fmt --manifest-path native/Cargo.toml -- --check`.

## Review Focus

- Source switch while paused, or paused mid-switch: no double-open capture thread and no lost engine session.
- Picked app closes mid-meeting: a status line and a still-usable picker; the meeting does not end.
- Two active Zoom processes: `auto` refuses to guess and asks instead of picking one.
- Global capture with nothing playing: the device opens and the engine sees silence, without an error loop.
- A persisted `app` source that no longer exists at next launch: falls back to the remembered name and the picker, never a crash.

---

### Task 1: Source discovery and resolution

**Files:**
- Modify: `dalistener/dashboard/windows_audio.py` (add `device_reader`, below `capture_process`)
- Modify: `dalistener/dashboard/background_capture.py:20` (import) and `:95-110` (delete `_device_reader`)
- Modify: `dalistener/native_worker.py` (add `scan_sources`, `resolve_source` below `selected_zoom`)
- Test: `tests/test_native.py`

**Interfaces:**
- Consumes: `windows_audio.app_sources() -> (list[AppSource], bool)`, `windows_audio.capture_process(source, stop, emit, ready)`, `audio.AudioDeviceService.resolve_output_loopback(device_id, follow_default)`.
- Produces:
  - `windows_audio.device_reader(device_id: str, microphone: bool) -> Callable[[Event, Callable, Callable], None]`
  - `native_worker.scan_sources() -> list[dict]` with items `{"kind","id","pid","name"}`
  - `native_worker.resolve_source(source: dict) -> tuple[str, Callable] | None`

- [ ] **Step 1: Write the failing tests**

```python
def _app(id="a1", pid=10, name="Zoom", active=True):
    return SimpleNamespace(id=id, pid=pid, name=name, active=active, created=1.0)

def test_scan_sources_lists_auto_active_apps_and_system(monkeypatch):
    monkeypatch.setattr(worker.windows_audio, "app_sources", lambda: ([_app(), _app("b2", 11, "Chrome")], False))
    items = worker.scan_sources()
    assert [item["kind"] for item in items] == ["auto", "app", "app", "system"]
    assert items[0]["name"] == "Zoom (auto)"
    assert [item["name"] for item in items[1:3]] == ["Zoom", "Chrome"]
    assert items[-1]["name"] == "All system audio"

def test_resolve_auto_needs_exactly_one_active_zoom(monkeypatch):
    monkeypatch.setattr(worker.windows_audio, "app_sources", lambda: ([], False))
    assert worker.resolve_source({"kind": "auto"}) is None
    monkeypatch.setattr(worker.windows_audio, "app_sources", lambda: ([_app(), _app("z2", 12, "Zoom")], False))
    assert worker.resolve_source({"kind": "auto"}) is None
    monkeypatch.setattr(worker.windows_audio, "app_sources", lambda: ([_app(), _app("b2", 11, "Chrome")], False))
    label, reader = worker.resolve_source({"kind": "auto"})
    assert label == "Zoom" and callable(reader)

def test_resolve_app_by_id_and_system_label(monkeypatch):
    monkeypatch.setattr(worker.windows_audio, "app_sources", lambda: ([_app("b2", 11, "Chrome")], False))
    assert worker.resolve_source({"kind": "app", "id": "missing"}) is None
    label, reader = worker.resolve_source({"kind": "app", "id": "b2", "pid": 11, "name": "Chrome"})
    assert label == "Chrome" and callable(reader)
    label, reader = worker.resolve_source({"kind": "system"})
    assert label == "All system audio" and callable(reader)
```

- `native_worker` must expose the module as `worker.windows_audio`; add `from .dashboard import windows_audio` to the imports so the test patches one place (check it stays cheap; `windows_audio` has no SoundCard import at module level).

- [ ] **Step 2: Run to verify the failures**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_native.py -q -k "scan_sources or resolve"` — Expected: FAIL, `AttributeError: module 'dalistener.native_worker' has no attribute 'scan_sources'`.

- [ ] **Step 3: Move the device reader and implement the helpers**

`windows_audio.py`: move `_device_reader` verbatim from `background_capture.py` (it only imports `..audio` lazily) as `device_reader`; `background_capture.py` imports it and uses `device_reader` at its two call sites (microphone and output rows).

`native_worker.py`:

```python
def scan_sources():
    items = [{"kind": "auto", "id": "", "pid": 0, "name": "Zoom (auto)"}]
    try:
        apps, _unknown = windows_audio.app_sources()
    except Exception:
        apps = []
    items.extend({"kind": "app", "id": app.id, "pid": app.pid, "name": app.name}
                 for app in apps if getattr(app, "active", False))
    items.append({"kind": "system", "id": "", "pid": 0, "name": "All system audio"})
    return items


def resolve_source(source):
    source = source or {}
    kind = source.get("kind") or "auto"
    if kind == "system":
        return "All system audio", windows_audio.device_reader("", False)
    apps, _unknown = windows_audio.app_sources()
    if kind == "app":
        target = next((app for app in apps if app.id == source.get("id")), None)
    else:
        matches = [app for app in apps if app.active and app.name.casefold() == "zoom"]
        target = matches[0] if len(matches) == 1 else None
    if target is None:
        return None
    return target.name, lambda stop, emit, ready: windows_audio.capture_process(target, stop, emit, ready)
```

- [ ] **Step 4: Run the tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_native.py -q -k "scan_sources or resolve"` plus `tests/test_dashboard.py -q` (the listener tests must still pass after the move). Expected: PASS.

---

### Task 2: Live capture switching

**Files:**
- Modify: `dalistener/native_worker.py:135-142` (`Meeting.__init__`), `:146-173` (`commands`), `:214-278` (`capture`), `:280-292` (`run`)
- Modify: `dalistener/dashboard/capture_inbox.py:14-16` (`EDITABLE_FIELDS`)
- Test: `tests/test_native.py`

**Interfaces:**
- Consumes: Task 1's `scan_sources`, `resolve_source`; `background_capture.SoundSource(identity, name, reader)`; `CaptureInbox.start/finish/update`.
- Produces: `Meeting.source: dict`, `Meeting.change_source(source: dict) -> bool`, `Meeting.capture() -> None` (no parameter), `native_worker.open_sound_source(identity: str, name: str, reader) -> SoundSource` (lazy `background_capture` import), `native_worker.target_gone(source: dict) -> bool`.

- [ ] **Step 1: Write the failing tests**

```python
class EngineFake:
    def __init__(self): self.starts = 0; self.stops = 0
    def start(self, *a): self.starts += 1
    def accept(self, frame): pass
    def stop(self): self.stops += 1

class StoreFake:
    def __init__(self): self.updates = []
    def start(self, *a): pass
    def finish(self, *a): pass
    def save_line(self, *a): return True
    def update(self, id, changes): self.updates.append(changes)

class FakeSourceBase:
    def __init__(self, identity, name, reader):
        self.identity, self.name, self.frames = identity, name, queue.Queue()
        self.stop, self.dropped = threading.Event(), 0
        self.ready = threading.Event(); self.ready.set()
    thread = SimpleNamespace(join=lambda timeout=None: None, is_alive=lambda: False)

def test_capture_switches_source_without_restarting(monkeypatch, tmp_path):
    readers = []
    class FakeSource(FakeSourceBase):
        def __init__(self, identity, name, reader):
            super().__init__(identity, name, reader); readers.append(self)
    labels = {"a": "Alpha", "b": "Beta"}
    def resolve(source):
        return labels[source["id"]], lambda stop, emit, ready: ready()
    monkeypatch.setattr(worker, "resolve_source", resolve)
    monkeypatch.setattr(worker, "open_sound_source", FakeSource)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start",
                                        "source": {"kind": "app", "id": "a"}})
    meeting.engine, meeting.store = EngineFake(), StoreFake()
    meeting.label = "test"

    async def run():
        task = asyncio.create_task(meeting.capture())
        while not readers:
            await asyncio.sleep(.01)
        meeting.change_source({"kind": "app", "id": "b"})
        while len(readers) < 2:
            await asyncio.sleep(.01)
        meeting.stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(run())
    assert [r.name for r in readers] == ["Alpha", "Beta"]
    assert readers[0].stop.is_set()
    assert meeting.engine.starts == 1 and meeting.engine.stops == 1
    assert [u["source_name"] for u in meeting.store.updates] == ["Alpha", "Beta"]

def test_pause_closes_and_resume_reopens(monkeypatch, tmp_path):
    readers = []
    class FakeSource(FakeSourceBase):
        def __init__(self, identity, name, reader):
            super().__init__(identity, name, reader); readers.append(self)
    monkeypatch.setattr(worker, "resolve_source", lambda source: ("Alpha", lambda *a: None))
    monkeypatch.setattr(worker, "open_sound_source", FakeSource)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start"})
    meeting.engine, meeting.store, meeting.label = EngineFake(), StoreFake(), "test"

    async def run():
        task = asyncio.create_task(meeting.capture())
        while not readers:
            await asyncio.sleep(.01)
        meeting.paused.set()
        while not readers[0].stop.is_set():
            await asyncio.sleep(.01)
        meeting.paused.clear()
        while len(readers) < 2:
            await asyncio.sleep(.01)
        meeting.stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(run())
    assert [r.name for r in readers] == ["Alpha", "Alpha"]
    assert meeting.engine.starts == 1

def test_closed_app_target_reports_and_keeps_meeting(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text)))
    monkeypatch.setattr(worker, "resolve_source", lambda source: ("Chrome", lambda *a: None))
    monkeypatch.setattr(worker, "scan_sources", lambda: [])
    states = {"gone": False}
    monkeypatch.setattr(worker, "target_gone", lambda source: states["gone"])
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start",
                                        "source": {"kind": "app", "id": "b2"}})
    meeting.engine, meeting.store, meeting.label = EngineFake(), StoreFake(), "test"

    async def run():
        states["gone"] = True
        task = asyncio.create_task(meeting.capture())
        for _ in range(300):
            if any(kind == "status" for kind, _ in events):
                break
            await asyncio.sleep(.01)
        meeting.stop.set()
        await asyncio.wait_for(task, 3)
    asyncio.run(run())
    assert ("status", "Chrome is no longer playing audio. Choose another source.") in events

def test_inbox_allows_source_name_update(tmp_path):
    store = worker.CaptureInbox(tmp_path / "assistant.db")
    store.start("cap", "meeting", "Meeting audio", 1.0)
    store.update("cap", {"source_name": "Chrome"})
    assert store.detail("cap")["source_name"] == "Chrome"
```

Import `queue` in the test module if absent.

- [ ] **Step 2: Run to verify the failures**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_native.py -q -k "capture_switches or source_name"` — Expected: FAIL (`TypeError: capture() missing 1 required positional argument` / `ValueError: Unsupported capture field`).

- [ ] **Step 3: Implement the mutable target loop**

`Meeting.__init__`: `self.source = dict(options.get("source") or {"kind": "auto"})`, `self.source_lock = threading.RLock()`, drop `self.resume_pending`.

`change_source`:

```python
def change_source(self, source):
    wanted = {key: source.get(key) for key in ("kind", "id", "pid", "name") if source.get(key) not in (None, "")}
    if wanted.get("kind") not in ("auto", "app", "system"):
        return False
    with self.source_lock:
        self.source = wanted
    return True
```

`capture` (rewrite of the loop; keep the memory-pressure check and drop warnings, remove the 2-second Zoom re-scan):

```python
    async def capture(self):
        ...
        self.store.start(self.id, "meeting", self.source.get("name") or "Meeting audio", time.time())
        opened, audio, label, sequence = None, None, "", 0
        while not self.stop.is_set():
            with self.source_lock:
                wanted = dict(self.source)
            if audio and (self.paused.is_set() or wanted != opened):
                audio.stop.set()
                await asyncio.to_thread(audio.thread.join, 1)
                audio, opened = None, None
            if self.paused.is_set():
                await asyncio.sleep(.1)
                continue
            if audio is None:
                resolved = await asyncio.to_thread(resolve_source, wanted)
                if resolved is None:
                    emit("sources", items=scan_sources())
                    emit("status", "No Zoom audio found. Choose an audio source.")
                    await asyncio.sleep(1)
                    continue
                label, reader = resolved
                audio = SoundSource(label, label, reader)
                if not await asyncio.to_thread(audio.ready.wait, 6) or audio.stop.is_set():
                    audio = None
                    emit("status", f"Cannot open {label} audio. Choose another source.")
                    await asyncio.sleep(1)
                    continue
                opened = wanted
                if self.store:
                    self.store.update(self.id, {"source_name": label})
                emit("live", f"{label} · {self.label}")
                continue
            if audio.stop.is_set():
                emit("status", f"{label} closed. Choose another audio source.")
                audio = None
                continue
            if target_gone(wanted):
                emit("sources", items=scan_sources())
                emit("status", f"{label} is no longer playing audio. Choose another source.")
                audio.stop.set(); audio = None
                continue
            try:
                _, samples = audio.frames.get_nowait()
            except queue.Empty:
                await asyncio.sleep(.015)
                continue
            self.engine.accept(AudioFrame(SourceKind.SYSTEM, sequence, 0, RATE, 1, samples))
            sequence += 1
```

`target_gone(source)` is a module helper: `True` when `kind == "app"` and no `app_sources()` entry has that `id`; `False` for `auto`/`system`. Check it at most once per second with a timestamp. `open_sound_source(identity, name, reader)` is the lazy-import wrapper the loop calls, so tests can replace the stream without loading SoundCard.

`run`: delete the `selected_zoom()` gate and call `asyncio.run(self.capture())`.

`capture_inbox.py`: add `"source_name"` to `EDITABLE_FIELDS`.

- [ ] **Step 4: Run the tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_native.py tests/test_dashboard.py -q`. Expected: PASS.

---

### Task 3: Worker protocol for sources

**Files:**
- Modify: `dalistener/native_worker.py:146-173` (`commands`), `:326-345` (`main`)
- Test: `tests/test_native.py`

**Interfaces:**
- Consumes: Task 1 helpers, Task 2 `change_source`.
- Produces: events `{"kind": "sources", "items": [...]}`; commands `{"cmd": "sources"}` and `{"cmd": "source", "source": {...}}`; `scan` and `start` no longer require Zoom.

- [ ] **Step 1: Write the failing tests**

```python
def test_source_command_switches_and_rejects_unknown(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    monkeypatch.setattr(worker, "resolve_source", lambda source: ("Chrome", lambda *a: None)
                        if source.get("id") == "b2" else None)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only"})
    meeting.commands_in = [{"cmd": "sources"}, {"cmd": "source", "source": {"kind": "app", "id": "b2", "name": "Chrome"}},
                           {"cmd": "source", "source": {"kind": "app", "id": "zz"}}, {"cmd": "stop"}]
    meeting.commands()
    kinds = [(kind, text) for kind, text, _ in events]
    assert kinds[0][0] == "sources" and kinds[0][1] == ""
    assert ("status", "Switching audio…") in kinds
    assert ("status", "That application is not playing audio.") in kinds
    assert meeting.source == {"kind": "app", "id": "b2", "name": "Chrome"}

def test_sources_command_lists_items(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    monkeypatch.setattr(worker, "scan_sources", lambda: [{"kind": "auto", "id": "", "pid": 0, "name": "Zoom (auto)"}])
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only"})
    meeting.commands_in = [{"cmd": "sources"}, {"cmd": "stop"}]
    meeting.commands()
    assert events[0] == ("sources", "", {"items": [{"kind": "auto", "id": "", "pid": 0, "name": "Zoom (auto)"}]})
```

- [ ] **Step 2: Run to verify the failure**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_native.py -q -k "source_command or scan_reports"` — Expected: FAIL (unknown command ignored, no `sources` event).

- [ ] **Step 3: Implement the commands**

In `commands()` before the `bookmark` branch:

```python
                elif cmd == "sources":
                    emit("sources", items=scan_sources())
                elif cmd == "source":
                    wanted = action.get("source") or {}
                    if wanted.get("kind") not in ("auto", "app", "system"):
                        emit("status", "Unknown audio source.")
                    elif resolve_source(wanted) is None:
                        emit("status", "That application is not playing audio.")
                    else:
                        self.change_source(wanted)
                        emit("status", "Switching audio…")
```

`main()` `scan` branch: `emit("sources", items=scan_sources())` then `emit("status", "Zoom audio ready" if selected_zoom() else "No Zoom audio found. Choose an audio source.")`.

- [ ] **Step 4: Run the tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_native.py -q`. Expected: PASS.

---

### Task 4: Native UI and persistence

**Files:**
- Modify: `native/src/desk.slint:60-101` (properties), `:143-172` (Home card)
- Modify: `native/src/main.rs:62-76` (`App` fields, `options`), `:100-120` (`load`), `:240-275` (actions), `:345-420` (events), `:430-470` (`main` init)
- Test: `native/src/main.rs` `#[cfg(test)]` module

**Interfaces:**
- Consumes: Task 3 protocol (`sources` event, `source`/`sources` commands, `source` in options).
- Produces: Slint properties `source-labels: [string]`, `source-index: int`; Rust `App.source: Value`, `App.sources: Vec<Value>`, `App.persist()`, `fn preferred_source(&Value) -> Value`, `fn source_index(sources: &[Value], wanted: &Value) -> i32`.

- [ ] **Step 1: Write the failing Rust tests**

```rust
    #[test]
    fn source_preference_round_trips() {
        assert_eq!(preferred_source(&json!({})), json!({"kind": "auto"}));
        let app = json!({"kind": "app", "id": "b2", "pid": 11, "name": "Chrome"});
        assert_eq!(preferred_source(&json!({"source": app.clone()})), app);
        let items = vec![json!({"kind": "auto"}), app.clone()];
        assert_eq!(source_index(&items, &app), 1);
        assert_eq!(source_index(&items, &json!({"kind": "app", "id": "gone"})), 0);
    }
```

- [ ] **Step 2: Run to verify the failure**

Run: `cargo test --locked --release --manifest-path native/Cargo.toml` — Expected: FAIL, `cannot find function preferred_source`.

- [ ] **Step 3: Implement the shell**

`desk.slint`, next to `strict`/`names`:

```
    in-out property <[string]> source-labels: ["Zoom (auto)"];
    in-out property <int> source-index;
```

Home card: replace the subtitle `"Join with computer audio. Only Zoom playback will be captured."` with `"Only the chosen audio source is captured. The microphone stays off."` and add above the button row:

```
                        ComboBox {
                            model: root.source-labels;
                            current-index: root.source-index;
                            enabled: !root.busy;
                            selected(index) => { root.source-index = index; root.action("source"); }
                        }
```

`main.rs`: add the two helpers, `App` fields `source: Value` (default `json!({"kind":"auto"})`) and `sources: Vec<Value>`; `options()` gains `"source": self.source.clone()`; `load()` sets `app.source = preferred_source(&v)`; `persist()` holds the file write currently in `save()`, with `save()` adding the message; the `"source"` action copies `sources[source_index]` into `source`, calls `persist()`, and, when `self.control.is_some()`, `self.send(json!({"cmd":"source","source":self.source}))`; `"scan"` gains an arm `"scan" if self.control.is_some() => self.send(json!({"cmd":"sources"}))`; a `"sources"` event branch fills `self.sources`, sets `source_labels` from each item's `name`, and sets `source_index` via `source_index(...)`. In `main()`, call `dispatch("scan")` after `app.load()` so the picker is populated at launch.

- [ ] **Step 4: Run the gates**

Run: `cargo fmt --manifest-path native/Cargo.toml -- --check && cargo test --locked --release --manifest-path native/Cargo.toml`. Expected: fmt clean, 2 tests pass.

---

### Task 5: Docs and end-to-end smoke

**Files:**
- Modify: `docs/NATIVE.md` (Processing section, Home/Settings description)
- Test: manual worker protocol + app launch

**Interfaces:**
- Consumes: everything above.
- Produces: documented behavior; no code.

- [ ] **Step 1: Update the docs**

`docs/NATIVE.md`: state that Home offers the audio source — Zoom auto, any app currently playing audio, or all system audio — that a switch applies immediately without restarting recognition, that a selected app is isolated and global capture is only used when chosen, and that no Zoom process leaves Start waiting for a choice.

- [ ] **Step 2: Smoke the worker protocol**

Run `.\.venv\Scripts\python.exe -c "..."` piping `{"cmd":"start","mode":"Transcript only","source":{"kind":"system"}}` to `-m dalistener.native_worker`, then `{"cmd":"stop"}` after ~8 s (the existing `scripts/smoke-native.py` pattern). Expected: `live` line containing `All system audio`, no traceback.

- [ ] **Step 3: Smoke the app**

`powershell -NoProfile -Command "Start-Process -FilePath 'native\target\release\dalistener-native.exe'"` with Zoom closed: Home shows the source row listing active apps and All system audio; Start with a choice opens the meeting instead of the old Zoom error message; switching mid-meeting emits the new source label. This is the only check for global capture opening on an idle device (Review Focus line 4): the `live` event must arrive while nothing plays.

- [ ] **Step 4: Full gates**

Run `.\.venv\Scripts\python.exe -m pytest -q` and the Rust gates from Global Constraints. Expected: all pass.
