"""Short-lived native desktop worker. JSON lines over inherited private pipes only."""
import asyncio
import contextlib
import json
import os
import queue
import re
import sqlite3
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
from .assistant import FILLERS, Chat, benchmark, question, question_parts
from .dashboard import windows_audio
from .dashboard.capture_inbox import CaptureInbox, timestamp
from .rag import MeetingRetriever

OUT = sys.stdout
LOCK = threading.Lock()
TOPIC_STOP = FILLERS | {
    "the", "a", "an", "and", "is", "to", "of", "it", "that", "in", "for", "on", "with", "this",
    "we", "you", "they", "do", "be", "have", "was", "were", "not", "but",
}


def emit(kind, text="", **data):
    with LOCK:
        print(json.dumps(dict(kind=kind, text=text, **data)), file=OUT, flush=True)

def _norm(text):
    return re.sub(r"\W+", "", text.casefold())


def history(root, request):
    from .dashboard.capture_inbox import CaptureInbox
    page = request["page"]
    store = CaptureInbox(root / ("assistant.db" if page == "Meetings" else "captures.db"))
    if request.get("count_only"):
        emit("inbox_count", count=store.pending_count())
        return
    if request.get("id"):
        key = request["id"]
        changes = {}
        if request.get("keep") and page == "Inbox":
            changes["kept"] = True
        if "note" in request:
            changes["note"] = request["note"][:20000]
        if page == "Meetings" and "project" in request:
            changes["collection"] = " ".join(str(request["project"] or "").split())
        if changes:
            store.update(key, changes)
        if changes.get("kept"):
            emit("kept", page=page, id=key)
            return
        item = store.detail(key)
        metadata = item["generated"] or {}
        if page == "Meetings" and "through_ms" in metadata:
            def timed(rows):
                return "\n".join(f'{timestamp(row["start_ms"])}  {row["text"]}' for row in rows)

            text = (f'Summary through {timestamp(metadata["through_ms"])}\n{item["summary"]}'
                    f'\n\nTopics\n{timed(metadata["topics"])}\n\nTranscript\n{timed(item["lines"])}')
        else:
            text = "\n\n".join(row["text"] for row in item["lines"])
        emit("detail", text, note=item["note"], page=page, project=item.get("collection") or "")
        return
    rows = store.list(page == "Library", request.get("query", ""), "", "", None, None, request.get("offset", 0))
    extra = {"count": store.pending_count()} if page == "Inbox" else {}
    emit("list", page=page, more=rows["more"], items=[
        [row["id"], (f'[{row["collection"]}] ' if row.get("collection") else "")
         + datetime.fromisoformat(row["started"]).astimezone().strftime("%b %d   %H:%M")
         + "     " + (row["title"] or row["source_name"]) + "     " + (row["preview"] or "")[:80]]
        for row in rows["items"]], **extra)


def validate(options):
    try:
        backend = connect(options)
        answer = "".join(Chat(backend).stream("Say hello.", limit=150)).strip()
    except ConfigurationError:
        raise
    except Exception:
        raise ConfigurationError(
            "Could not reach the answer server. Check the address and your network.")
    if not answer:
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
        self.start_ms = 0
        self.pending = queue.Queue(1)
        self.check_queue = queue.Queue(1)
        self.generation = 0
        self.last = ("", 0)
        self.lock = threading.RLock()
        self.topic_queue = queue.Queue(1)
        self.topic_lines = deque(maxlen=12)
        self.last_topic = None
        self.publication = threading.Lock()
        self.summary = ""
        self.timeline = []
        self.first_line = ""
        self.dirty = deque()
        self.dirty_size = 0
        self.final_count = 0
        self.save_overview = None
        self.names = tuple(dict.fromkeys(
            name.strip()[:40] for name in str(options.get("names") or "Vlad,Vladimir").split(",")
            if name.strip()
        ))[:8]

    def accept(self, text, start_ms=0):
        with self.lock:
            self.start_ms = start_ms
            self.lines.append(text)
            line = f"{timestamp(start_ms)}  {text}"
            self.first_line = self.first_line or line[:240]
            self.topic_lines.append(line)
            self.final_count += 1
            self.dirty.append((self.final_count, start_ms, line[:4000]))
            self.dirty_size += len(self.dirty[-1][2]) + 1
            while self.dirty_size > 4001:
                self.dirty_size -= len(self.dirty.popleft()[2]) + 1
            context = list(self.topic_lines)[-3:]
            limit = (601 - len(context)) // len(context)
            emit("context", "\n".join(line[:limit] for line in context))
            with contextlib.suppress(queue.Full):
                self.topic_queue.put_nowait(None)
            if self.stop.is_set():
                return
            prompt = question(text, not self.options.get("strict"), self.names)
            norm = re.sub(r"\W+", "", prompt.casefold())
            if not prompt or (norm == self.last[0] and time.monotonic() - self.last[1] < 25):
                return
            self.last = (norm, time.monotonic())
            self.ask(prompt, automatic=True)

    def ask(self, prompt="", style="", *, automatic=False):
        with self.lock:
            prompt = prompt.strip() if isinstance(prompt, str) else prompt
            retrieval_query = prompt
            if not prompt:
                latest = self.lines[-1] if self.lines else ""
                detected = question(latest, not self.options.get("strict"), self.names) if latest else ""
                prompt = detected or ("What should I say next about the latest discussion?" if latest else "")
                if detected:
                    retrieval_query = detected
                elif prompt:
                    retrieval_query = " ".join(line.split("  ", 1)[-1] for line in list(self.topic_lines)[-3:])
            if not prompt or self.stop.is_set():
                return
            self.generation += 1
            self.latest = prompt
            emit("question", prompt, generation=self.generation, start_ms=self.start_ms)
            if not self.chat:
                return
            norm = re.sub(r"\W+", "", prompt.casefold())
            evidence_lines = []
            for i, line in enumerate(self.lines):
                prefix, tail = question_parts(line)
                if re.sub(r"\W+", "", line.casefold()) == norm:
                    continue
                if (automatic and i == len(self.lines) - 1) or re.sub(r"\W+", "", tail.casefold()) == norm:
                    line = prefix
                if line:
                    evidence_lines.append(line)
            evidence = "\n".join(evidence_lines)[-4000:]
            with contextlib.suppress(queue.Empty):
                self.pending.get_nowait()
            self.pending.put_nowait((self.generation, prompt, evidence, style or self.options["style"],
                                     self.start_ms, retrieval_query))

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
                self.topic_queue.get(timeout=.5)
            except queue.Empty:
                pass
            self.refresh()

    def highlights(self, lines):
        selected = []
        space = 600 - len(self.first_line)
        for line in reversed(lines):
            if line == self.first_line or space < 2:
                continue
            if selected and len(line) + 1 > space:
                break
            selected.append(line[:space - 1])
            space -= len(selected[-1]) + 1
        previous = self.summary.removeprefix(self.first_line).strip()
        if previous and space > 1:
            selected.append(previous[:space - 1])
        return "\n".join([self.first_line, *reversed(selected)])

    def refresh(self, closing=False):
        with self.lock:
            now = time.monotonic()
            if not self.dirty:
                return
            if not closing and (self.stop.is_set() or (
                    self.last_topic is not None and now - self.last_topic < 30)):
                return
            self.last_topic = now
            first_ms = self.dirty[0][1]
            through, start_ms, _ = self.dirty[-1]
            lines = [line for _, _, line in self.dirty]
            recent = list(self.topic_lines)
            previous = self.summary

        result = {}
        if self.chat and not closing:
            with contextlib.suppress(Exception):
                result = self.chat.overview(previous, "\n".join(lines), "\n".join(recent)[-4000:])

        with self.publication:
            if self.stop.is_set() and not closing:
                return
            if result:
                self.summary = result["summary"]
                topic = result["topic"]
            else:
                self.summary = self.highlights(lines)
                topic = self.topic_now(line.split("  ", 1)[1] for line in recent)
            if topic and (not self.timeline or
                          self.timeline[-1]["text"].casefold().split() != topic.casefold().split()):
                self.timeline.append(dict(start_ms=first_ms, text=topic))
            with self.lock:
                while self.dirty and self.dirty[0][0] <= through:
                    self.dirty_size -= len(self.dirty.popleft()[2]) + 1
            emit("overview", self.summary, start_ms=start_ms, topics=self.timeline.copy())
            if self.save_overview:
                self.save_overview(self.summary, self.timeline, start_ms)

    def close_notes(self):
        # Drain any publication already writing to SQLite, never the HTTP request.
        with self.publication:
            self.stop.set()
        self.refresh(closing=True)

    @staticmethod
    def split_reply(answer):
        text = (answer or "").strip()
        if text.casefold().startswith("ask:"):
            first, _, body = text.partition("\n")
            return first[4:].strip(), body.strip()
        return "", text

    @staticmethod
    def parse(answer, prompt):
        ask, text = Replies.split_reply(answer)
        abstain = not text or bool(re.fullmatch(r"\W*abstain\W*", text, re.I))
        if abstain:
            text = f"I’d clarify “{prompt[:120]}” before committing. What can we verify first?"
        return ask, text, abstain

    FOLLOW_MARKER = re.compile(r"(?i)^follow[\s\-]*up\s*:\s*(.*)$")

    @staticmethod
    def split_coaching(body, *, final):
        """Separate a trailing 'Follow-up: <question?>' line from answer text."""
        lines = body.split("\n")
        follow_up = ""
        if lines:
            last = lines[-1]
            match = Replies.FOLLOW_MARKER.match(last.strip())
            if match:
                candidate = match.group(1).strip()
                if candidate and candidate.endswith("?"):
                    follow_up = candidate
                    lines = lines[:-1]
                elif not final:
                    lines = lines[:-1]
            elif not final and last.strip() and "follow-up:".startswith(last.strip().casefold()):
                lines = lines[:-1]
        return "\n".join(lines), follow_up

    def current(self, seq):
        return not self.stop.is_set() and seq == self.generation

    def run(self):
        while not self.stop.is_set():
            try:
                seq, prompt, context, style, start_ms, retrieval_query = self.pending.get(timeout=.5)
            except queue.Empty:
                continue
            if not self.current(seq):
                continue
            snippets = ()
            if self.library:
                try:
                    retrieved = self.library.retrieve(retrieval_query, context, start_ms)
                except Exception:
                    retrieved = None
                if retrieved is not None:
                    context, snippets = retrieved
            meta = dict(generation=seq, start_ms=start_ms)
            answer = ""
            last = -1.
            try:
                for chunk in self.chat.stream(prompt, context, style, snippets):
                    answer += chunk
                    if len(answer) > 8000:
                        raise ValueError("Oversized reply")
                    with self.lock:
                        if not self.current(seq):
                            break
                        now = time.monotonic()
                        if now - last < .06:
                            continue
                        ask, body = self.split_reply(answer)
                        prefix = body.casefold().strip()
                        if ("ask:".startswith(prefix)
                                or "abstain".startswith(re.sub(r"^\W+|\W+$", "", prefix))):
                            continue
                        text, follow_up = self.split_coaching(body, final=False)
                        emit("answer", text, ask=ask, follow_up=follow_up, confidence=None, **meta)
                        last = now
                else:
                    with self.lock:
                        if not self.current(seq):
                            continue
                        ask, text, abstain = self.parse(answer, prompt)
                        meta["ask"] = ask
                        meta["abstain"] = abstain
                        if text != self.split_reply(answer)[1]:
                            emit("answer", "Needs confirmation.", follow_up="What would confirm this?",
                                confidence=0., basis="General suggestion",
                                gap="Verify against the transcript.", source="", final=True, **meta)
                            continue
                        body, follow_up = self.split_coaching(text, final=True)
                        if follow_up and _norm(follow_up) in {_norm(prompt), _norm(ask)}:
                            follow_up = ""
                        meta["follow_up"] = follow_up
                        emit("answer", body, confidence=None, final=True, **meta)
                        with contextlib.suppress(queue.Empty):
                            self.check_queue.get_nowait()
                        self.check_queue.put_nowait((prompt, body, context, snippets, meta))
            except Exception:
                with self.lock:
                    if self.current(seq):
                        emit("answer_failed", "Answer failed. Try again.", generation=seq)

    def checks(self):
        while not self.stop.is_set():
            try:
                prompt, text, context, snippets, meta = self.check_queue.get(timeout=.5)
            except queue.Empty:
                continue
            with self.lock:
                if not self.current(meta["generation"]):
                    continue
            try:
                result = self.chat.check_support(prompt, text, context, snippets)
            except Exception:
                result = dict(confidence=0., basis="Unverified", source="", gap="Evidence check unavailable.")
            with self.lock:
                if self.current(meta["generation"]):
                    emit("answer", text, final=True, **meta, **result)


def selected_zoom():
    matches = [s for s in windows_audio.app_sources()[0] if s.active and s.name.casefold() == "zoom"]
    return matches[0] if len(matches) == 1 else None


def zoom_ready(items):
    # Exactly one active Zoom process, counting only app rows whose generated
    # " · <pid>" suffix is removed. No match, multiple matches or a failed
    # enumeration never indicate detection.
    matches = 0
    for item in items:
        if item.get("kind") != "app":
            continue
        name = item["name"]
        if " · " in name:
            name = name.rsplit(" · ", 1)[0]
        matches += name.casefold() == "zoom"
    return matches == 1


def emit_sources():
    items = scan_sources()
    emit("sources", items=items, zoom_ready=zoom_ready(items))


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
        self.retriever = None
        self.engine = None
        self.label = ""
        self.commands_in = ()
        self.source = dict(options.get("source") or {"kind": "auto"})
        self.source_lock = threading.RLock()
        self.source_seq = 0
        self.last_pressure = -60.

    def change_source(self, source, seq=None):
        wanted = {key: source.get(key) for key in ("kind", "id", "pid", "name")
                  if source.get(key) not in (None, "")}
        if wanted.get("kind") not in ("auto", "app", "system"):
            return False
        with self.source_lock:
            if seq is None:
                seq = self.source_seq + 1
            elif seq <= self.source_seq:
                return False  # stale request
            self.source_seq = seq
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
                    emit_sources()
                elif cmd == "source":
                    # Register the request; the capture loop resolves it. An
                    # invalid switch pauses there instead of leaving a reader.
                    if not self.change_source(action.get("source") or {}, action.get("seq")):
                        emit("status", "Unknown audio source.")
                    elif action.get("resume"):
                        self.paused.clear()
                        emit("status", "Resuming audio…")
                elif cmd == "bookmark" and self.store:
                    previous = self.store.detail(self.id)["note"]
                    self.store.update(self.id, {"note": (previous + "\n\n" + action["text"][:4000]).strip()})
                    emit("status", "Answer bookmarked in Meetings.")
                elif cmd == "ask":
                    if not self.replies.chat:
                        emit("status", "Suggestions are off in transcript-only mode.")
                    else:
                        text = (action.get("text") or "").strip()
                        if text or self.replies.lines:
                            self.replies.ask(text, action.get("style", ""))
                        else:
                            emit("status", "Wait for a complete line of speech.")
        finally:
            self.stop.set()

    def transcript(self, event):
        if self.store.save_line(event, event.utterance_id, 0):
            final = event.stability == "final"
            emit("line", event.text, final=final, start_ms=event.start_ms)
            if final:
                self.replies.accept(event.text, event.start_ms)
                if self.retriever is not None:
                    self.retriever.add_final(event.utterance_id, event.start_ms, event.text)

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

    def save_overview(self, summary, topics, through_ms):
        try:
            self.store.save_overview(self.id, summary, topics, through_ms)
        except sqlite3.Error:
            emit("error", "Could not save meeting summary. Transcription continues.")

    async def capture(self):
        from .dashboard.windows_audio import RATE
        from .models import SourceKind, AudioFrame, TranscriptionLanguage
        self.engine.start(self.id, [SourceKind.SYSTEM], TranscriptionLanguage.ENGLISH)
        self.store = CaptureInbox(self.root / "assistant.db")
        self.store.start(self.id, "meeting", self.source.get("name") or "Meeting audio", time.time())
        project = " ".join(str(self.options.get("project") or "").split())
        if project:
            self.store.update(self.id, {"collection": project})
        if self.replies.chat:
            self.retriever = MeetingRetriever(self.root / "assistant.db", self.id, project)
            self.replies.library = self.retriever
            threading.Thread(target=self.retriever.run, args=(self.stop,), daemon=True).start()
        self.replies.save_overview = self.save_overview
        if self.replies.chat:
            threading.Thread(target=self.replies.run, daemon=True).start()
            threading.Thread(target=self.replies.checks, daemon=True).start()
        threading.Thread(target=self.replies.topics, daemon=True).start()
        audio = None
        opened = None
        opened_seq = -1
        label = ""
        joining = None
        sequence = 0
        drops = 0
        last_gone = 0.0
        try:
            while not self.stop.is_set():
                with self.source_lock:
                    wanted = dict(self.source)
                    wanted_seq = self.source_seq
                if joining is not None:
                    # A stale reader that outlived its join keeps its reference;
                    # no replacement opens until it exits.
                    if joining.thread.is_alive():
                        await asyncio.sleep(.05)
                        continue
                    joining = None
                if audio and (self.paused.is_set() or wanted != opened or wanted_seq != opened_seq):
                    audio.stop.set()
                    await asyncio.to_thread(audio.thread.join, 1)
                    joining = audio if audio.thread.is_alive() else None
                    audio, opened = None, None
                if self.paused.is_set():
                    await asyncio.sleep(.1)
                    continue
                if audio is None:
                    try:
                        resolved = await asyncio.to_thread(resolve_source, wanted)
                    except Exception:
                        resolved = None
                        emit_sources()
                        if wanted_seq == 0:
                            emit("status", "Cannot check audio sources right now.")
                            await asyncio.sleep(1)
                            continue
                        self.paused.set()
                        emit("source_failed",
                             f"Audio paused. Could not open {wanted.get('name') or 'the selected source'}.",
                             seq=wanted_seq, source=wanted)
                        continue
                    if self.stop.is_set():
                        break
                    with self.source_lock:
                        superseded = self.source_seq != wanted_seq
                    if resolved is None:
                        emit_sources()
                        if wanted_seq == 0:
                            emit("status", "No Zoom audio found. Choose an audio source.")
                            await asyncio.sleep(1)
                            continue
                        if superseded:
                            continue
                        self.paused.set()
                        emit("source_failed",
                             f"Audio paused. Could not open {wanted.get('name') or 'the selected source'}.",
                             seq=wanted_seq, source=wanted)
                        continue
                    label, reader = resolved
                    candidate = open_sound_source(label, label, reader)
                    ready = await asyncio.to_thread(candidate.ready.wait, 6)
                    if self.stop.is_set():
                        candidate.stop.set()
                        joining = candidate if candidate.thread.is_alive() else None
                        break
                    with self.source_lock:
                        superseded = self.source_seq != wanted_seq
                    if self.paused.is_set() or superseded:
                        candidate.stop.set()
                        joining = candidate if candidate.thread.is_alive() else None
                        continue
                    if not ready or candidate.stop.is_set():
                        candidate.stop.set()
                        joining = candidate if candidate.thread.is_alive() else None
                        if wanted_seq == 0:
                            emit("status", f"Cannot open {label} audio. Choose another source.")
                            await asyncio.sleep(1)
                            continue
                        if superseded:
                            continue
                        self.paused.set()
                        emit("source_failed", f"Audio paused. Could not open {label}.",
                             seq=wanted_seq, source=wanted)
                        continue
                    audio = candidate
                    opened = wanted
                    opened_seq = wanted_seq
                    drops = 0
                    if self.store:
                        self.store.update(self.id, {"source_name": label})
                    emit("live", f"{label} · {self.label}".rstrip(" ·"),
                         seq=opened_seq, source=wanted, source_label=label,
                         answers_available=self.replies.chat is not None)
                    if (psutil.virtual_memory().percent > 90
                            and time.monotonic() - self.last_pressure > 60):
                        self.last_pressure = time.monotonic()
                        emit("error", "Low available memory. Close unused applications.")
                    continue
                if audio.stop.is_set():
                    audio, opened = None, None
                    self.paused.set()
                    emit("source_failed", f"{label} closed. Choose another audio source.",
                         seq=opened_seq, source=wanted)
                    continue
                if time.monotonic() - last_gone > 1:
                    last_gone = time.monotonic()
                    if await asyncio.to_thread(target_gone, wanted):
                        emit_sources()
                        ended = ("Zoom audio ended. Choose an audio source."
                                 if wanted.get("kind") == "auto"
                                 else f"{label} is no longer playing audio. Choose another source.")
                        emit("status", ended)
                        audio.stop.set()
                        await asyncio.to_thread(audio.thread.join, 1)
                        joining = audio if audio.thread.is_alive() else None
                        audio, opened = None, None
                        self.paused.set()
                        emit("source_failed", ended, seq=opened_seq, source=wanted)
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
            self.stop.set()
            try:
                self.engine.stop()
            finally:
                try:
                    self.replies.close_notes()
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
            emit_sources()
            emit("status", "Audio sources checked.")
    except ConfigurationError as exc:
        emit("error", str(exc))
    except Exception as exc:
        emit("error", f"{type(exc).__name__} · Check Zoom audio, local speech and server settings.")


if __name__ == "__main__":
    main()
