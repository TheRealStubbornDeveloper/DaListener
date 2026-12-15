"""Short-lived native desktop worker. JSON lines over inherited private pipes only."""
import asyncio
import contextlib
import json
import os
import queue
import re
import sys
import threading
import time
import uuid
from collections import Counter, deque
from datetime import datetime
from pathlib import Path

import psutil
from platformdirs import user_data_path

from .answer_provider import ConfigurationError, connect, remember_key
from .assistant import FILLERS, Chat, benchmark, question
from .dashboard import windows_audio
from .dashboard.capture_inbox import CaptureInbox
from .library import TranscriptLibrary

OUT = sys.stdout
LOCK = threading.Lock()
TOPIC_STOP = FILLERS | {
    "the", "a", "an", "and", "is", "to", "of", "it", "that", "in", "for", "on", "with", "this",
    "we", "you", "they", "do", "be", "have", "was", "were", "not", "but",
}


def emit(kind, text="", **data):
    with LOCK:
        print(json.dumps(dict(kind=kind, text=text, **data)), file=OUT, flush=True)


def history(root, request):
    from .dashboard.capture_inbox import CaptureInbox
    page = request["page"]
    store = CaptureInbox(root / ("assistant.db" if page == "Meetings" else "captures.db"))
    if request.get("id"):
        key = request["id"]
        if request.get("keep") and page == "Inbox":
            store.update(key, {"kept": True})
        if "note" in request:
            store.update(key, {"note": request["note"][:20000]})
        item = store.detail(key)
        emit("detail", "\n\n".join(row["text"] for row in item["lines"]), note=item["note"], page=page)
        return
    rows = store.list(page == "Library", request.get("query", ""), "", "", None, None, request.get("offset", 0))
    emit("list", page=page, more=rows["more"], items=[
        [row["id"], datetime.fromisoformat(row["started"]).astimezone().strftime("%b %d   %H:%M")
         + "     " + (row["title"] or row["source_name"]) + "     " + (row["preview"] or "")[:80]]
        for row in rows["items"]])


def validate(options):
    backend = connect(options)
    if not "".join(Chat(backend).stream("Say hello.", limit=150)).strip():
        raise ConfigurationError("No answer received. Check the model ID.")
    remember_key(options)
    emit("status", f"Connected to {backend.model}. Speech stays on this PC.")


class Replies:
    def __init__(self, options, stop):
        self.options = options
        self.stop = stop
        self.chat = None
        self.latest = ""
        self.library = None
        self.lines = deque(maxlen=40)
        self.pending = queue.Queue(1)
        self.generation = 0
        self.last = ("", 0)
        self.lock = threading.RLock()
        self.topic_queue = queue.Queue(1)
        self.topic_lines = deque(maxlen=12)
        self.last_topic = 0.0
        self.names = tuple(dict.fromkeys(
            name.strip()[:40] for name in str(options.get("names") or "Vlad,Vladimir").split(",")
            if name.strip()
        ))[:8]

    def accept(self, text):
        with self.lock:
            self.lines.append(text)
            self.note_topic([text])
            prompt = question(text, not self.options.get("strict"), self.names)
            norm = re.sub(r"\W+", "", prompt.casefold())
            if not prompt or (norm == self.last[0] and time.monotonic() - self.last[1] < 25):
                return
            self.last = (norm, time.monotonic())
            self.ask(prompt)

    def ask(self, prompt="", style=""):
        with self.lock:
            prompt = prompt or (self.lines[-1] if self.lines else "")
            if not prompt:
                return
            emit("question", prompt)
            if not self.chat:
                return
            self.generation += 1
            self.latest = prompt
            with contextlib.suppress(queue.Empty):
                self.pending.get_nowait()
            self.pending.put_nowait((self.generation, prompt, "\n".join(self.lines), style or self.options["style"]))

    def note_topic(self, lines):
        with self.lock:
            self.topic_lines.extend(lines)
            now = time.monotonic()
            if now - self.last_topic < 30:
                return
            self.last_topic = now
            if self.chat:
                with contextlib.suppress(queue.Full):
                    self.topic_queue.put_nowait("\n".join(self.topic_lines))
            else:
                words = self.topic_now(self.topic_lines)
                if words:
                    emit("topic", words)

    def topic_now(self, lines):
        words = [
            word for text in lines
            for word in re.findall(r"[a-z0-9']+", text.casefold())
            if len(word) > 1 and word not in TOPIC_STOP
        ]
        return " ".join(word for word, _ in Counter(words).most_common(3))

    def topics(self):
        while not self.stop.is_set():
            try:
                context = self.topic_queue.get(timeout=.5)
            except queue.Empty:
                continue
            try:
                words = " ".join("".join(self.chat.topic(context)).split())
            except Exception:
                continue
            if words and not self.stop.is_set():
                emit("topic", words.strip('." ') [:60])

    @staticmethod
    def parse(answer, snippets=()):
        text = (answer or "").strip()
        ask = ""
        if text.casefold().startswith("ask:") and "\n" in text:
            first, _, rest = text.partition("\n")
            ask = first[4:].strip()
            text = rest.strip()
        if text.casefold().strip(" .!") == "abstain":
            return "", "Not enough context yet. I'll answer once the meeting covers it.", "abstain"
        return ask, text, "library" if snippets else "meeting"

    def run(self):
        while not self.stop.is_set():
            try:
                seq, prompt, context, style = self.pending.get(timeout=.5)
            except queue.Empty:
                continue
            snippets = ()
            if self.library:
                try:
                    snippets = tuple(self.library.search(prompt))
                except Exception:
                    snippets = ()
            answer = ""
            shown = ""
            ask = ""
            settled = False
            last = 0
            try:
                for chunk in self.chat.stream(prompt, context, style, snippets):
                    answer += chunk
                    if not settled:
                        if "\n" not in answer and len(answer) <= 240:
                            continue
                        first, _, rest = answer.partition("\n")
                        ask = first[4:].strip() if first.casefold().startswith("ask:") else ""
                        shown = rest if ask else answer
                        settled = True
                    else:
                        shown += chunk
                    if len(shown) > 8000:
                        break
                    with self.lock:
                        if self.stop.is_set() or seq != self.generation:
                            break
                        now = time.monotonic()
                        if (now - last >= .06 and shown.strip()
                                and not shown.strip().casefold().startswith("abstain")):
                            emit("answer", shown, ask=ask,
                                 confidence="library" if snippets else "meeting",
                                 source=snippets[0].capture if snippets else "",
                                 score=round(snippets[0].score, 2) if snippets else 0)
                            last = now
                else:
                    with self.lock:
                        if seq == self.generation:
                            final_ask, text, confidence = self.parse(answer, snippets)
                            emit("answer", text, ask=final_ask, confidence=confidence,
                                 source=snippets[0].capture if snippets else "",
                                 score=round(snippets[0].score, 2) if snippets else 0)
            except Exception:
                if seq == self.generation and not self.stop.is_set():
                    emit("error", "Answer failed. Check your model or provider. Transcription continues.")


def selected_zoom():
    matches = [s for s in windows_audio.app_sources()[0] if s.active and s.name.casefold() == "zoom"]
    return matches[0] if len(matches) == 1 else None


def scan_sources():
    items = [{"kind": "auto", "id": "", "pid": 0, "name": "Zoom (auto)"}]
    try:
        apps, _unknown = windows_audio.app_sources()
    except Exception:
        apps = []
    active = [app for app in apps if getattr(app, "active", False)]
    counts = Counter(app.name for app in active)
    items.extend({"kind": "app", "id": app.id, "pid": app.pid,
                  "name": app.name if counts[app.name] == 1 else f"{app.name} · {app.pid}"}
                 for app in active)
    items.append({"kind": "system", "id": "", "pid": 0, "name": "All system audio"})
    return items


def open_sound_source(identity, name, reader):
    from .dashboard.background_capture import SoundSource
    return SoundSource(identity, name, reader)


def target_gone(source):
    kind = (source or {}).get("kind")
    if kind == "auto":
        return selected_zoom() is None
    if kind != "app":
        return False
    try:
        apps, _unknown = windows_audio.app_sources()
    except Exception:
        return False
    pid = source.get("pid")
    return not any(app.id == source.get("id") and (not pid or app.pid == pid) for app in apps)


def resolve_source(source):
    source = source or {}
    kind = source.get("kind") or "auto"
    if kind == "system":
        return "All system audio", windows_audio.device_reader("", False)
    apps, _unknown = windows_audio.app_sources()
    if kind == "app":
        pid = source.get("pid")
        target = next((app for app in apps
                       if app.id == source.get("id") and (not pid or app.pid == pid)), None)
    else:
        matches = [app for app in apps if app.active and app.name.casefold() == "zoom"]
        target = matches[0] if len(matches) == 1 else None
    if target is None:
        return None
    return target.name, lambda stop, emit, ready: windows_audio.capture_process(target, stop, emit, ready)


class Meeting:
    def __init__(self, root, options):
        self.root = root
        self.options = options
        self.stop = threading.Event()
        self.paused = threading.Event()
        self.replies = Replies(options, self.stop)
        self.id = uuid.uuid4().hex
        self.store = None
        self.engine = None
        self.label = ""
        self.commands_in = ()
        self.source = dict(options.get("source") or {"kind": "auto"})
        self.source_lock = threading.RLock()
        self.last_pressure = -60.

    def change_source(self, source):
        wanted = {key: source.get(key) for key in ("kind", "id", "pid", "name")
                  if source.get(key) not in (None, "")}
        if wanted.get("kind") not in ("auto", "app", "system"):
            return False
        with self.source_lock:
            self.source = wanted
        return True

    def commands(self):
        try:
            for action in self.commands_in:
                cmd = action["cmd"]
                if cmd == "stop":
                    return
                if cmd == "pause":
                    self.paused.set()
                    emit("paused", "Paused")
                elif cmd == "resume":
                    self.paused.clear()
                    emit("status", "Resuming audio…")
                elif cmd == "sources":
                    emit("sources", items=scan_sources())
                elif cmd == "source":
                    wanted = action.get("source") or {}
                    if wanted.get("kind") not in ("auto", "app", "system"):
                        emit("status", "Unknown audio source.")
                    else:
                        try:
                            resolved = resolve_source(wanted)
                        except Exception:
                            emit("status", "Cannot check audio sources right now.")
                        else:
                            if resolved is None:
                                emit("status", "That application is not playing audio.")
                            else:
                                self.change_source(wanted)
                                emit("status", "Switching audio…")
                elif cmd == "bookmark" and self.store:
                    previous = self.store.detail(self.id)["note"]
                    self.store.update(self.id, {"note": (previous + "\n\n" + action["text"][:4000]).strip()})
                    emit("status", "Answer bookmarked in Meetings.")
                elif cmd == "ask":
                    if not self.replies.chat:
                        emit("status", "Suggestions are off in transcript-only mode.")
                    elif not self.replies.lines:
                        emit("status", "Wait for a complete line of speech.")
                    else:
                        self.replies.ask(action.get("text", ""), action.get("style", ""))
        finally:
            self.stop.set()

    def transcript(self, event):
        if self.store.save_line(event, event.utterance_id, 0):
            final = event.stability == "final"
            emit("line", event.text, final=final)
            if final and not self.stop.is_set():
                self.replies.accept(event.text)

    def prepare(self, stack):
        from .transcription import MoonshineEngine
        opts = self.options
        emit("status", "Preparing local English speech recognition…")
        self.engine = MoonshineEngine(self.root / "Models" / "LocalFallback" / "Moonshine",
                                      "efficient", self.transcript, enable_finalizer=False)
        stack.callback(self.engine.close)
        self.engine.prepare()
        self.label = "Local speech only"
        if opts.get("mode") != "Server":
            if opts.get("cmd") == "benchmark":
                start = time.perf_counter()
                duration = self.engine.calibrate(stream_count=1)
                emit("metrics", f"Local speech · {(time.perf_counter()-start)/duration:.2f}s per audio second")
            return
        emit("status", "Connecting to the answer server…")
        try:
            backend = connect(opts)
        except ConfigurationError as error:
            emit("error", str(error))
            return
        except Exception:
            emit("error", "Answer server unavailable. Check the address, model and credentials. Speech stays local.")
            return
        self.replies.chat = Chat(backend)
        self.label = "Local speech  /  " + backend.model
        if opts.get("cmd") == "benchmark":
            metrics = benchmark(self.engine, self.replies.chat)
            emit("metrics", f"{backend.model}  ·  Local speech {metrics['rtf']:.2f}s per audio second"
                 f"  ·  First output {metrics['first']:.2f}s  ·  {metrics['rate']:.0f} chunks/s")

    async def capture(self):
        from .dashboard.windows_audio import RATE
        from .models import SourceKind, AudioFrame, TranscriptionLanguage
        self.engine.start(self.id, [SourceKind.SYSTEM], TranscriptionLanguage.ENGLISH)
        self.store = CaptureInbox(self.root / "assistant.db")
        self.store.start(self.id, "meeting", self.source.get("name") or "Meeting audio", time.time())
        self.replies.library = TranscriptLibrary(self.root / "assistant.db", self.id)
        threading.Thread(target=self.replies.run, daemon=True).start()
        threading.Thread(target=self.replies.topics, daemon=True).start()
        audio = None
        opened = None
        label = ""
        sequence = 0
        drops = 0
        last_gone = 0.0
        try:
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
                    audio = open_sound_source(label, label, reader)
                    if not await asyncio.to_thread(audio.ready.wait, 6) or audio.stop.is_set():
                        audio = None
                        emit("status", f"Cannot open {label} audio. Choose another source.")
                        await asyncio.sleep(1)
                        continue
                    if self.paused.is_set() or self.stop.is_set():
                        audio.stop.set()
                        audio = None
                        continue
                    opened = wanted
                    drops = 0
                    if self.store:
                        self.store.update(self.id, {"source_name": label})
                    emit("live", f"{label} · {self.label}".rstrip(" ·"))
                    if (psutil.virtual_memory().percent > 90
                            and time.monotonic() - self.last_pressure > 60):
                        self.last_pressure = time.monotonic()
                        emit("error", "Low available memory. Close unused applications.")
                    continue
                if audio.stop.is_set():
                    emit("status", f"{label} closed. Choose another audio source.")
                    audio, opened = None, None
                    continue
                if time.monotonic() - last_gone > 1:
                    last_gone = time.monotonic()
                    if await asyncio.to_thread(target_gone, wanted):
                        emit("sources", items=scan_sources())
                        ended = ("Zoom audio ended. Choose an audio source."
                                 if wanted.get("kind") == "auto"
                                 else f"{label} is no longer playing audio. Choose another source.")
                        emit("status", ended)
                        audio.stop.set()
                        await asyncio.to_thread(audio.thread.join, 1)
                        audio, opened = None, None
                        continue
                if drops != audio.dropped:
                    drops = audio.dropped
                    if time.monotonic() - self.last_pressure > 15:
                        self.last_pressure = time.monotonic()
                        emit("error", "Audio is falling behind. Close unused applications.")
                try:
                    _, samples = audio.frames.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(.015)
                    continue
                self.engine.accept(AudioFrame(SourceKind.SYSTEM, sequence, 0, RATE, 1, samples))
                sequence += 1
        finally:
            if audio:
                audio.stop.set()
            try:
                self.engine.stop()
            finally:
                self.store.finish(self.id, time.time())

    def run(self):
        testing = self.options["cmd"] == "benchmark"
        threading.Thread(target=self.commands, daemon=True).start()
        with contextlib.ExitStack() as stack:
            self.prepare(stack)
            if not testing and not self.stop.is_set():
                asyncio.run(self.capture())


def pipe_messages():
    # A blocking CRT read holds a descriptor lock during native DLL loading on
    # Windows. Read directly from the inherited pipe, including the first frame.
    import _winapi
    import msvcrt
    handle = msvcrt.get_osfhandle(sys.stdin.fileno())
    pending = b""
    while True:
        try:
            available, _ = _winapi.PeekNamedPipe(handle)
            if not available:
                time.sleep(.08)
                continue
            block, _ = _winapi.ReadFile(handle, min(available, 65536))
        except BrokenPipeError:
            return
        if not block:
            return
        pending += block
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            yield json.loads(line)
        if len(pending) > 1024 * 1024:
            raise ValueError("Request too large")


def main():
    global OUT
    # Keep native libraries and download progress out of the protocol.
    OUT = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdin.reconfigure(encoding="utf-8")
    root = Path(os.environ.get("DALISTENER_DATA_DIR") or user_data_path("DaListener", "DaListener")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    try:
        commands = pipe_messages()
        opts = next(commands)
        cmd = opts["cmd"]
        if cmd == "history":
            history(root, opts)
        elif cmd == "validate":
            validate(opts)
        elif cmd in ("start", "benchmark"):
            meeting = Meeting(root, opts)
            meeting.commands_in = commands
            meeting.run()
        elif cmd == "scan":
            emit("sources", items=scan_sources())
            emit("status", "Zoom audio ready" if selected_zoom() else "No Zoom audio found. Choose an audio source.")
    except ConfigurationError as exc:
        emit("error", str(exc))
    except Exception as exc:
        emit("error", f"{type(exc).__name__} · Check Zoom audio, local speech and server settings.")


if __name__ == "__main__":
    main()
