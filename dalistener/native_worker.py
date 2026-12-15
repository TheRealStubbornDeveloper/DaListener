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
from collections import deque
from datetime import datetime
from pathlib import Path

import psutil
from platformdirs import user_data_path

from .answer_provider import ConfigurationError, connect, remember_key
from .assistant import Chat, benchmark, question

OUT = sys.stdout
LOCK = threading.Lock()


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
        self.lines = deque(maxlen=28)
        self.pending = queue.Queue(1)
        self.generation = 0
        self.last = ("", 0)
        self.lock = threading.RLock()

    def accept(self, text):
        with self.lock:
            self.lines.append(text)
            prompt = question(text, not self.options.get("strict"))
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

    def run(self):
        while not self.stop.is_set():
            try:
                seq, prompt, context, style = self.pending.get(timeout=.5)
            except queue.Empty:
                continue
            answer = ""
            last = 0
            try:
                for chunk in self.chat.stream(prompt, context, style):
                    if len(answer) > 8000:
                        break
                    answer += chunk
                    with self.lock:
                        if self.stop.is_set() or seq != self.generation:
                            break
                        now = time.monotonic()
                        if now - last >= .06:
                            emit("answer", answer)
                            last = now
                else:
                    with self.lock:
                        if seq == self.generation:
                            emit("answer", answer)
            except Exception:
                if seq == self.generation and not self.stop.is_set():
                    emit("error", "Answer failed. Check your model or provider. Transcription continues.")


def selected_zoom():
    from .dashboard.windows_audio import app_sources
    matches = [s for s in app_sources()[0] if s.active and s.name.casefold() == "zoom"]
    return matches[0] if len(matches) == 1 else None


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
        self.resume_pending = False
        self.last_pressure = -60.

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
                    self.resume_pending = True
                    self.paused.clear()
                    emit("status", "Reconnecting Zoom audio…")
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

    async def capture(self, source):
        from .dashboard.windows_audio import capture_process, RATE
        from .dashboard.background_capture import SoundSource
        from .models import SourceKind, AudioFrame, TranscriptionLanguage
        from .dashboard.capture_inbox import CaptureInbox
        self.engine.start(self.id, [SourceKind.SYSTEM], TranscriptionLanguage.ENGLISH)
        self.store = CaptureInbox(self.root / "assistant.db")
        self.store.start(self.id, "zoom", "Zoom", time.time())
        threading.Thread(target=self.replies.run, daemon=True).start()
        audio = None
        try:
            sequence = 0
            last_scan = 0
            drops = 0
            while not self.stop.is_set():
                if self.paused.is_set():
                    if audio:
                        audio.stop.set()
                        await asyncio.to_thread(audio.thread.join, 1)
                        audio = None
                    await asyncio.sleep(.1)
                    continue
                if time.monotonic() - last_scan > 2 or audio is None or self.resume_pending:
                    current = await asyncio.to_thread(selected_zoom)
                    if current != source:
                        emit("status", "Zoom audio changed or ended. Start again to reconnect.")
                        break
                    last_scan = time.monotonic()
                    if self.paused.is_set() or self.stop.is_set():
                        continue
                    if self.resume_pending and audio:
                        emit("live", self.label)
                    self.resume_pending = False
                    if (psutil.virtual_memory().percent > 90
                            and last_scan - self.last_pressure > 60):
                        self.last_pressure = last_scan
                        emit("error", "Low available memory. Close unused applications.")
                if audio is None:
                    audio = SoundSource("zoom", "Zoom", lambda *args: capture_process(source, *args))
                    if not await asyncio.to_thread(audio.ready.wait, 6) or audio.stop.is_set():
                        raise RuntimeError("Cannot open Zoom audio")
                    if self.paused.is_set() or self.stop.is_set():
                        continue
                    drops = 0
                    emit("live", self.label)
                if audio.stop.is_set():
                    raise RuntimeError("Zoom disconnected")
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
        if not testing:
            source = selected_zoom()
            if not source:
                emit("status", "Join Zoom with computer audio. One active Zoom audio process is required.")
                return
        threading.Thread(target=self.commands, daemon=True).start()
        with contextlib.ExitStack() as stack:
            self.prepare(stack)
            if not testing and not self.stop.is_set():
                asyncio.run(self.capture(source))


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
            emit("status", "Zoom audio ready" if selected_zoom() else "Waiting for one active Zoom audio session")
    except ConfigurationError as exc:
        emit("error", str(exc))
    except Exception as exc:
        emit("error", f"{type(exc).__name__} · Check Zoom audio, local speech and server settings.")


if __name__ == "__main__":
    main()
