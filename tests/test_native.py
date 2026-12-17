import asyncio
import httpx
import json
import os
import queue
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from dalistener.assistant import Chat, question
from dalistener.answer_provider import DEFAULT_BASE, ChatCompletions, ConfigurationError, connect, provider
from dalistener import native_worker as worker
from dalistener.dashboard import windows_audio
from dalistener.dashboard.capture_inbox import CaptureInbox
from dalistener.library import Snippet
from dalistener.models import TranscriptEvent, SourceKind, Stability


@pytest.mark.parametrize("utterance,expected", [
    ("What's the migration plan?", True),
    ("We need another server. How would you handle that", True),
    ("Please walk us through the design", True),
    ("Any thoughts", True),
    ("It was helpful to hear your thoughts.", False),
    ("You know?", False), ("I have a question.", False), ("Can", False),
])
def test_detection(utterance, expected):
    assert bool(question(utterance)) == expected
    assert bool(question(utterance, False)) == (expected and utterance.endswith("?"))


@pytest.mark.parametrize("utterance,expected", [
    ("Oh, and?", ""),
    ("I think knew at his role, Um, and so he's coming in and asking a little bit more about what, um, what?", ""),
    ("How much automation specifically we had, Um, and was eager to like.", ""),
    ("Oh, do you know somebody that she may have forgotten?",
     "do you know somebody that she may have forgotten?"),
    ("Do we have a whole lot for Friday, or are we going to cancel Friday?",
     "Do we have a whole lot for Friday, or are we going to cancel Friday?"),
    ("Vlad, status?", ""),
])
def test_detection_rejects_asr_fragments(utterance, expected):
    assert question(utterance) == expected


def test_detection_accepts_named_question():
    assert question("Vlad, status?", True, ("Vlad", "Vladimir")) == "Vlad, status?"
    assert question("Vlad, status", True, ("Vlad", "Vladimir")) == "Vlad, status"
    assert question("Vladivostok rollout status?") == "Vladivostok rollout status?"
    assert question("How would you handle that", True, ("Vlad",)) == "How would you handle that"


def test_detection_rejects_name_mentions_and_statement_clauses():
    names = ("Vlad", "Vladimir")
    assert question("Thank you, Vlad.", True, names) == ""
    assert question("Vlad, you were not in this meeting, but it was very high.", True, names) == ""
    assert question("What we've done is like they want more.", True, names) == ""


def _app(id="a1", pid=10, name="Zoom", active=True):
    return SimpleNamespace(id=id, pid=pid, name=name, active=active, created=1.0)


def test_scan_sources_lists_auto_active_apps_and_system(monkeypatch):
    monkeypatch.setattr(worker.windows_audio, "app_sources",
                        lambda: ([_app(), _app("b2", 11, "Chrome")], False))
    items = worker.scan_sources()
    assert [item["kind"] for item in items] == ["auto", "app", "app", "system"]
    assert items[0]["name"] == "Zoom (auto)"
    assert [item["name"] for item in items[1:3]] == ["Zoom", "Chrome"]
    assert items[-1]["name"] == "All system audio"


def test_resolve_auto_needs_exactly_one_active_zoom(monkeypatch):
    monkeypatch.setattr(worker.windows_audio, "app_sources", lambda: ([], False))
    assert worker.resolve_source({"kind": "auto"}) is None
    monkeypatch.setattr(worker.windows_audio, "app_sources",
                        lambda: ([_app(), _app("z2", 12, "Zoom")], False))
    assert worker.resolve_source({"kind": "auto"}) is None
    monkeypatch.setattr(worker.windows_audio, "app_sources",
                        lambda: ([_app(), _app("b2", 11, "Chrome")], False))
    label, reader = worker.resolve_source({"kind": "auto"})
    assert label == "Zoom" and callable(reader)


def test_resolve_app_by_id_and_system_label(monkeypatch):
    monkeypatch.setattr(worker.windows_audio, "app_sources",
                        lambda: ([_app("b2", 11, "Chrome")], False))
    assert worker.resolve_source({"kind": "app", "id": "missing"}) is None
    label, reader = worker.resolve_source({"kind": "app", "id": "b2", "pid": 11, "name": "Chrome"})
    assert label == "Chrome" and callable(reader)
    label, reader = worker.resolve_source({"kind": "system"})
    assert label == "All system audio" and callable(reader)


class EngineFake:
    def __init__(self): self.starts = 0; self.stops = 0
    def start(self, *a): self.starts += 1
    def accept(self, frame): pass
    def stop(self): self.stops += 1


class StoreFake:
    def __init__(self, *args): self.updates = []
    def start(self, *a): pass
    def finish(self, *a): pass
    def save_line(self, *a): return True
    def save_overview(self, *a): self.overview = a
    def update(self, id, changes): self.updates.append(changes)


class FakeSourceBase:
    def __init__(self, identity, name, reader):
        self.identity, self.name, self.frames = identity, name, queue.Queue()
        self.stop, self.dropped = threading.Event(), 0
        self.ready = threading.Event(); self.ready.set()
    thread = SimpleNamespace(join=lambda timeout=None: None, is_alive=lambda: False)


def test_capture_switches_source_without_restarting(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    readers = []
    class FakeSource(FakeSourceBase):
        def __init__(self, identity, name, reader):
            super().__init__(identity, name, reader); readers.append(self)
    labels = {"a": "Alpha", "b": "Beta"}
    def resolve(source):
        return labels[source["id"]], lambda stop, emit, ready: ready()
    monkeypatch.setattr(worker, "resolve_source", resolve)
    monkeypatch.setattr(worker, "open_sound_source", FakeSource)
    monkeypatch.setattr(worker, "CaptureInbox", StoreFake)
    monkeypatch.setattr(worker, "target_gone", lambda source: False)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start",
                                        "source": {"kind": "app", "id": "a"}})
    meeting.engine = EngineFake()
    meeting.label = "test"

    async def run():
        task = asyncio.create_task(meeting.capture())
        # Wait for the first live event so the initial open is fully published.
        for _ in range(300):
            if any(kind == "live" for kind, _, _ in events):
                break
            await asyncio.sleep(.01)
        meeting.change_source({"kind": "app", "id": "b"})
        for _ in range(300):
            if len(meeting.store.updates) >= 2:
                break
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
    monkeypatch.setattr(worker, "CaptureInbox", StoreFake)
    monkeypatch.setattr(worker, "target_gone", lambda source: False)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start"})
    meeting.engine, meeting.label = EngineFake(), "test"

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
    monkeypatch.setattr(worker, "open_sound_source", FakeSourceBase)
    monkeypatch.setattr(worker, "CaptureInbox", StoreFake)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start",
                                        "source": {"kind": "app", "id": "b2"}})
    meeting.engine, meeting.label = EngineFake(), "test"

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


def test_source_command_switches_and_rejects_unknown(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only"})
    meeting.commands_in = [
        {"cmd": "sources"},
        {"cmd": "source", "source": {"kind": "app", "id": "b2", "name": "Chrome"}, "seq": 1},
        {"cmd": "source", "source": {"kind": "bogus"}},
        {"cmd": "stop"},
    ]
    meeting.commands()
    kinds = [(kind, text) for kind, text, _ in events]
    assert kinds[0][0] == "sources" and kinds[0][1] == ""
    # commands registers the request; an unknown kind is rejected without opening.
    assert meeting.source == {"kind": "app", "id": "b2", "name": "Chrome"}
    assert meeting.source_seq == 1
    assert ("status", "Unknown audio source.") in kinds
    assert not [event for event in events if event[1] in ("Switching audio…", "That application is not playing audio.")]


def test_sources_command_lists_items(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    monkeypatch.setattr(worker, "scan_sources",
                        lambda: [{"kind": "auto", "id": "", "pid": 0, "name": "Zoom (auto)"}])
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only"})
    meeting.commands_in = [{"cmd": "sources"}, {"cmd": "stop"}]
    meeting.commands()
    assert events[0] == ("sources", "", {"items": [{"kind": "auto", "id": "", "pid": 0, "name": "Zoom (auto)"}],
                                         "zoom_ready": False})


def test_zoom_ready_counts_single_active_zoom():
    assert worker.zoom_ready([{"kind": "auto", "name": "Zoom (auto)"},
                              {"kind": "app", "name": "Zoom"}]) is True
    assert worker.zoom_ready([{"kind": "app", "name": "zoom · 11"}]) is True
    assert worker.zoom_ready([{"kind": "app", "name": "Zoom · 11"},
                              {"kind": "app", "name": "Zoom · 12"}]) is False
    assert worker.zoom_ready([{"kind": "app", "name": "Chrome"}]) is False
    assert worker.zoom_ready([]) is False


def test_chat_injects_library_only_when_given():
    seen = []

    class Backend:
        def complete(self, messages, limit):
            seen.append(messages[-1]["content"])
            yield "ok"

    list(Chat(Backend()).stream("What about the export?", "context", "Shorter", ()))
    list(Chat(Backend()).stream(
        "What about the export?", "context", "Shorter",
        (Snippet(0.94, "Q3 planning", 1.0, "ship the invoice export before Friday"),)))
    assert "Earlier meetings:" not in seen[0]
    assert "Earlier meetings:" in seen[1] and "0.94" in seen[1] and "Q3 planning" in seen[1]
    assert seen[1].index("Meeting so far:") < seen[1].index("Earlier meetings:") < seen[1].index("Question:")


def test_topic_throttles_and_emits(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    clock = [0]
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    labels = iter(["Invoice export", "invoice   EXPORT", "Release dates", "Invoice export"])
    replies = worker.Replies({"style": "Shorter"}, threading.Event())
    replies.chat = SimpleNamespace(overview=lambda previous, lines, topic_lines: {
        "topic": next(labels), "summary": previous + lines[-20:]})
    replies.accept("Invoice export", 1000)
    replies.refresh()
    clock[0] = 29
    replies.accept("Still blocked", 29000)
    replies.refresh()
    assert len([e for e in events if e[0] == "overview"]) == 1
    clock[0] = 30
    replies.refresh()  # timeout during silence
    for now, text in [(60, "Release dates"), (90, "Back to invoices")]:
        clock[0] = now
        replies.accept(text, now * 1000)
        replies.refresh()
    assert [t["start_ms"] for t in events[-1][2]["topics"]] == [1000, 60000, 90000]
    assert "01:30" in events[-2][1] and "00:01" not in events[-2][1]


def test_shutdown_during_overview(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda k, text="", **kw: events.append((k, text, kw)))
    started, release = threading.Event(), threading.Event()
    def delayed(*args):
        started.set()
        release.wait(2)
        return {"summary": "Obsolete", "topic": "Earlier plan"}
    replies = worker.Replies({"style": "Technical"}, threading.Event())
    replies.chat = SimpleNamespace(overview=delayed)
    replies.accept("First proposal", 0)
    thread = threading.Thread(target=replies.refresh)
    thread.start()
    assert started.wait(1)
    replies.stop.set()
    replies.accept("Can we ship Friday?", 65000)
    replies.close_notes()
    release.set()
    thread.join(2)
    assert not thread.is_alive() and replies.pending.empty()
    assert events[-1][0] == "overview" and events[-1][2]["start_ms"] == 65000
    assert "First proposal" in events[-1][1] and "01:05" in events[-1][1]
    assert not any(e[1] == "Obsolete" for e in events)


def test_stale_check_does_not_publish(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda k, text="", **kw: events.append((k, text)))
    started, release = threading.Event(), threading.Event()
    def delayed(*args):
        started.set()
        release.wait(2)
        return {"confidence": 1.}
    replies = worker.Replies({"style": "Technical"}, threading.Event())
    replies.chat = SimpleNamespace(check_support=delayed)
    replies.check_queue.put(("First?", "Yes.", "", (), {"generation": 0}))
    thread = threading.Thread(target=replies.checks)
    thread.start()
    assert started.wait(1)
    replies.ask("Second?")
    release.set()
    # A second job acts as a barrier after the stale response.
    started.clear()
    replies.check_queue.put(("Second?", "Maybe.", "", (), {"generation": 1}))
    assert started.wait(1)
    replies.stop.set()
    thread.join(2)
    assert ("answer", "Yes.") not in events


def test_local_topic_words():
    replies = worker.Replies({"style": "Shorter"}, threading.Event())
    assert replies.topic_now(["We need the invoice export.", "The invoice export is blocked."]) == \
        "invoice export need"


@pytest.mark.parametrize("raw", ["", "ABSTAIN", "Ask: Ship?\naBstain!"])
def test_parse_recovery(raw):
    assert worker.Replies.parse(raw, "Ship?")[1] == \
        "I’d clarify “Ship?” before committing. What can we verify first?"
    assert worker.Replies.parse(raw, "Ship?")[2] is True
    assert worker.Replies.parse("Ask: Ship?\nAbstain if unsure.", "Ship?") == \
        ("Ship?", "Abstain if unsure.", False)


@pytest.mark.parametrize("chunks", [[], ["Ask: Ship?\nA", "BST", "AIN!"]])
def test_no_sentinel_flash(monkeypatch, chunks):
    replies = worker.Replies({"style": "Technical"}, threading.Event())
    replies.chat = SimpleNamespace(stream=lambda *args: iter(chunks))
    answers = []
    def record(kind, text="", **data):
        if kind == "answer":
            answers.append((text, data))
            replies.stop.set()
    monkeypatch.setattr(worker, "emit", record)
    replies.ask("Ship?")
    replies.run()
    text, data = answers[0]
    assert text == "Needs confirmation." and data["follow_up"] == "What would confirm this?"
    assert data["confidence"] == 0 and data["basis"] == "General suggestion"
    assert replies.check_queue.empty()


def test_transcript_only_isolated_overviews(monkeypatch, tmp_path):
    monkeypatch.setattr(worker, "emit", lambda *args, **kw: None)
    store = CaptureInbox(tmp_path / "assistant.db")
    for key in ("Alpha", "Beta"):
        meeting = worker.Meeting(tmp_path, {"mode": "Local"})
        meeting.store, meeting.id = store, key
        store.start(key, "meeting", key, 0)
        store.update(key, {"note": "Bookmark"})
        meeting.replies.save_overview = meeting.save_overview
        meeting.replies.accept(key + " planning", 3661000)
        meeting.replies.refresh()
        meeting.replies.accept("Closing " + key, 3665000)
        meeting.replies.close_notes()
        store.finish(key, 4000)
    for key in ("Alpha", "Beta"):
        item = store.detail(key)
        assert item["summary"] == f"61:01  {key} planning\n61:05  Closing {key}"
        assert item["note"] == "Bookmark"


def test_run_emits_checked_answer(monkeypatch):
    events, done = [], threading.Event()
    def record(kind, text="", **data):
        events.append((kind, text, data))
        if kind == "answer" and data["confidence"] is not None:
            done.set()
    monkeypatch.setattr(worker, "emit", record)
    calls = []
    class Backend:
        def complete(self, messages, limit):
            calls.append(str(messages))
            if len(calls) == 1:
                yield "Ask: Ship?\nFriday is proposed. Approval is pending."
            else:
                yield json.dumps({"checks": [
                    dict(sentence=1, state="supported", id="M1", quote="Friday is proposed", gap=""),
                    dict(sentence=2, state="missing", id="", quote="", gap="Confirm approval.")]})

    replies = worker.Replies({"style": "Shorter"}, threading.Event())
    replies.chat = Chat(Backend())
    replies.library = SimpleNamespace(retrieve=lambda q, c, s, limit=3: (c, [Snippet(.95, "Planning", 1., "Other work")]))
    replies.accept("Friday is proposed", 62000)
    replies.accept("Can we ship Friday?", 65000)
    assert events[-1][2] == dict(start_ms=65000, generation=1)
    for target in (replies.run, replies.checks):
        threading.Thread(target=target, daemon=True).start()
    assert done.wait(2)
    replies.stop.set()
    assert "0.95" not in calls[1] and calls[1].count("Can we ship Friday?") == 1
    assert events[-2][2]["confidence"] is None
    _, text, data = events[-1]
    assert text == "Friday is proposed. Approval is pending."
    assert data["confidence"] == .5 and data["gap"] == "Confirm approval."
    assert data["ask"] == "Ship?" and data["basis"] == "Meeting" and not data["source"]
    assert data["start_ms"] == 65000 and data["generation"] == 1


def test_unresolved_auto_waits_and_emits_sources(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text)))
    monkeypatch.setattr(worker, "resolve_source", lambda source: None)
    monkeypatch.setattr(worker, "scan_sources", lambda: [{"kind": "auto", "name": "Zoom (auto)"}])
    monkeypatch.setattr(worker, "CaptureInbox", StoreFake)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start"})
    meeting.engine = EngineFake()

    async def run():
        task = asyncio.create_task(meeting.capture())
        for _ in range(300):
            if any(kind == "status" for kind, _ in events):
                break
            await asyncio.sleep(.01)
        meeting.stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(run())
    assert ("sources", "") in events
    assert ("status", "No Zoom audio found. Choose an audio source.") in events


def test_scan_sources_disambiguates_duplicate_names(monkeypatch):
    monkeypatch.setattr(worker.windows_audio, "app_sources",
                        lambda: ([_app("c1", 11, "Chrome"), _app("c1", 12, "Chrome")], False))
    names = [item["name"] for item in worker.scan_sources()[1:3]]
    assert names == ["Chrome · 11", "Chrome · 12"]


def test_resolve_app_matches_pid_when_given(monkeypatch):
    seen = []
    monkeypatch.setattr(worker.windows_audio, "app_sources",
                        lambda: ([_app("c1", 11, "Chrome"), _app("c1", 12, "Chrome")], False))
    monkeypatch.setattr(worker.windows_audio, "capture_process",
                        lambda app, stop, emit, ready: seen.append(app.pid))
    assert worker.resolve_source({"kind": "app", "id": "c1", "pid": 99}) is None
    label, reader = worker.resolve_source({"kind": "app", "id": "c1", "pid": 12})
    reader(None, None, None)
    assert label == "Chrome" and seen == [12]
    assert worker.target_gone({"kind": "app", "id": "c1", "pid": 11}) is False
    assert worker.target_gone({"kind": "app", "id": "c1", "pid": 99}) is True


def test_target_gone_for_auto_follows_zoom(monkeypatch):
    monkeypatch.setattr(worker, "selected_zoom", lambda: None)
    assert worker.target_gone({"kind": "auto"}) is True
    monkeypatch.setattr(worker, "selected_zoom", lambda: object())
    assert worker.target_gone({"kind": "auto"}) is False


def test_target_gone_is_throttled(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(worker, "target_gone", lambda source: calls.append(source) or False)
    monkeypatch.setattr(worker, "resolve_source", lambda source: ("Alpha", lambda *a: None))
    monkeypatch.setattr(worker, "open_sound_source", FakeSourceBase)
    monkeypatch.setattr(worker, "CaptureInbox", StoreFake)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start"})
    meeting.engine = EngineFake()

    async def run():
        task = asyncio.create_task(meeting.capture())
        await asyncio.sleep(.45)
        meeting.stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(run())
    assert len(calls) < 5


def test_pause_during_open_does_not_emit_live(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text)))
    monkeypatch.setattr(worker, "resolve_source", lambda source: ("Alpha", lambda *a: None))
    opening = []
    class SlowSource(FakeSourceBase):
        def __init__(self, identity, name, reader):
            super().__init__(identity, name, reader)
            self.ready.clear()
            opening.append(self)
    monkeypatch.setattr(worker, "open_sound_source", SlowSource)
    monkeypatch.setattr(worker, "CaptureInbox", StoreFake)
    monkeypatch.setattr(worker, "target_gone", lambda source: False)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start"})
    meeting.engine, meeting.label = EngineFake(), "test"

    async def run():
        task = asyncio.create_task(meeting.capture())
        while not opening:
            await asyncio.sleep(.01)
        meeting.paused.set()
        opening[0].ready.set()
        await asyncio.sleep(.2)
        meeting.stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(run())
    assert not [kind for kind, _ in events if kind == "live"]


def test_source_switch_exception_pauses_without_retry(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))

    def resolve(source):
        if source["id"] == "b":
            raise OSError("audio service unavailable")
        return ("Alpha", lambda *a: None)

    meeting, readers = _capture_meeting(tmp_path, monkeypatch,
                                        source={"kind": "app", "id": "a"}, resolve=resolve)

    async def run():
        task = asyncio.create_task(meeting.capture())
        while len(readers) < 1:
            await asyncio.sleep(.01)
        meeting.change_source({"kind": "app", "id": "b"}, seq=1)
        for _ in range(300):
            if any(kind == "source_failed" for kind, _, _ in events):
                break
            await asyncio.sleep(.01)
        meeting.stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(run())
    failed = [event for event in events if event[0] == "source_failed"]
    assert len(failed) == 1 and failed[0][2]["seq"] == 1
    assert meeting.paused.is_set()
    assert len(readers) == 1
    assert meeting.engine.starts == 1 and meeting.engine.stops == 1


def test_inbox_allows_source_name_update(tmp_path):
    store = CaptureInbox(tmp_path / "assistant.db")
    store.start("cap", "meeting", "Meeting audio", 1.0)
    store.update("cap", {"source_name": "Chrome"})
    assert store.detail("cap")["source_name"] == "Chrome"


def test_replies_uses_configured_names(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda *event, **kw: events.append(event))
    worker.Replies({"style": "Technical", "names": "Alex"}, threading.Event()).accept("Alex, status?")
    assert [event[0] for event in events if event[0] == "question"] == ["question"]
    events.clear()
    worker.Replies({"style": "Technical"}, threading.Event()).accept("Alex, status?")
    assert not [event for event in events if event[0] == "question"]


@pytest.mark.parametrize("base", ["http://service.test/v1", "https://user:key@a.com",
                                   "https://api.test/?key=123", "file:///tmp/x", "http://localhost.invalid"])
def test_provider_restrictions(base):
    with pytest.raises(ValueError):
        provider(base)
    assert provider("https://example.org/v1")[1] != provider("https://example.org/v2")[1]
    assert provider("http://127.0.0.1:1234/v1/")[0].endswith("v1")


def test_question_preserves_facts_in_same_final(monkeypatch):
    monkeypatch.setattr(worker, "emit", lambda *args, **kw: None)
    replies = worker.Replies({"style": "Technical"}, threading.Event())
    replies.chat = object()
    replies.accept("Friday is proposed. Can we ship?", 65000)
    for automatic in (True, False):
        if not automatic:
            replies.ask("Can we ship?")
        assert replies.pending.get_nowait()[1:] == ("Can we ship?", "Friday is proposed.", "Technical", 65000, "Can we ship?")


def test_question_queue_is_bounded_and_isolated(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda *a, **kw: events.append(a))
    a, b = [worker.Replies({"style": "Technical"}, threading.Event()) for _ in range(2)]
    a.chat = Chat(ChatCompletions("", ""))
    for line in ["Any thoughts?", "any thoughts", "How can we help?"]:
        a.accept(line)
    assert sum(e[0] == "question" for e in events) == 2
    assert a.pending.get_nowait() == (2, "How can we help?", "Any thoughts?\nany thoughts", "Technical", 0, "How can we help?")
    a.ask("Any thoughts?")
    assert a.pending.get_nowait()[2] == "How can we help?"
    assert not b.lines and b.pending.empty()


def test_chat_stream_has_no_redirects(monkeypatch):
    from contextlib import contextmanager
    @contextmanager
    def stream(method, url, **kwargs):
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        assert "private start" not in json.dumps(kwargs["json"])
        assert url == "https://provider.test/v1/chat/completions"
        chunks = ['data: {"choices":[{"delta":{"content":"Hello"}}]}', "data: [DONE]"]
        yield SimpleNamespace(raise_for_status=lambda: None, headers={}, iter_lines=lambda: chunks)
    monkeypatch.setattr("httpx.stream", stream)
    assert list(Chat(ChatCompletions("https://provider.test/v1", "x", "key")).stream("What?", "private start" + "a"*5000)) == ["Hello"]


def test_no_automatic_cloud(monkeypatch, tmp_path):
    from dalistener.transcription import MoonshineEngine
    monkeypatch.setattr(MoonshineEngine, "prepare", lambda self: None)
    monkeypatch.setattr(worker, "connect", lambda opts: pytest.fail("no permission for remote calls"))
    events = []
    monkeypatch.setattr(worker, "emit", lambda *a, **kw: events.append(a))
    session = worker.Meeting(tmp_path, {"mode": "Automatic"})
    with worker.contextlib.ExitStack() as stack:
        session.prepare(stack)
    assert session.replies.chat is None
    assert session.label == "Local speech only"


def test_zoom_only(monkeypatch):
    zoom = SimpleNamespace(name="Zoom", active=True)
    browser = SimpleNamespace(name="Chrome", active=True)
    for sources, result in [([browser], None), ([zoom, browser], zoom), ([zoom, zoom], None)]:
        monkeypatch.setattr(windows_audio, "app_sources", lambda: (sources, False))
        assert worker.selected_zoom() is result


def test_capture_and_history(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda *a, **kw: events.append((a, kw)))
    meeting = worker.Meeting(tmp_path, {"mode": "Local", "style": "Technical"})
    class Speech:
        def start(self, session, sources, lang):
            assert session == meeting.id and sources == [SourceKind.SYSTEM]

        def accept(self, frame):
            assert frame.sample_rate == 48000
            for revision, stability, text in [(1, Stability.DRAFT, "How"),
                                              (2, Stability.FINAL, "How do we start?"),
                                              (3, Stability.FINAL, "Overwritten?")]:
                meeting.transcript(TranscriptEvent(meeting.id, SourceKind.SYSTEM, "utt", text,
                                                   0, 300, revision, stability))
            meeting.stop.set()

        def stop(self):
            meeting.transcript(TranscriptEvent(meeting.id, SourceKind.SYSTEM, "tail", "Final decision.",
                                               65000, 66000, 1, Stability.FINAL))
    meeting.engine = Speech()

    def capture(stop, emit, ready):
        ready()
        emit(np.zeros(1440, dtype=np.float32))
        stop.wait(2)
    monkeypatch.setattr(worker, "resolve_source", lambda source: ("Zoom", capture))
    asyncio.run(asyncio.wait_for(meeting.capture(), timeout=3))
    assert not (tmp_path / "captures.db").exists()
    item = CaptureInbox(tmp_path / "assistant.db").detail(meeting.id)
    assert item["ended"] and len(item["lines"]) == 2
    assert item["generated"]["through_ms"] == 65000
    assert "Final decision." in item["summary"] and "Overwritten" not in item["summary"]
    assert [kw["start_ms"] for (kind, _), kw in events if kind == "line"] == [0, 0, 65000]
    assert item["lines"][0]["text"] == "How do we start?"
    worker.history(tmp_path, {"page": "Meetings", "id": meeting.id, "note": "Keep this"})
    assert events[-1][1]["note"] == "Keep this"
    detail = events[-1][0][1]
    assert "Summary through 01:05" in detail and "Topics" in detail and "01:05  Final decision." in detail
    store = CaptureInbox(tmp_path / "assistant.db")
    store.save_overview(meeting.id, "Late", [], 0)
    assert store.detail(meeting.id)["summary"] == item["summary"]
    store.start("legacy", "meeting", "Legacy", 1)
    store.save_line(TranscriptEvent("legacy", SourceKind.SYSTEM, "a", "Legacy text",
                                   0, 10, 1, Stability.FINAL), "a", 0)
    worker.history(tmp_path, {"page": "Meetings", "id": "legacy"})
    assert events[-1][0][1] == "Legacy text"


def test_server_autodiscovery_and_manual_override(monkeypatch):
    def get(url, **kwargs):
        assert url == DEFAULT_BASE + "/models"
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data": [{"id": "any-chat"}]})
    monkeypatch.setattr(httpx, "get", get)
    assert connect({}).model == "any-chat"
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: pytest.fail("manual override must skip discovery"))
    assert connect({"base": DEFAULT_BASE + "/", "model": "custom"}).model == "custom"
    # A key on the default base is allowed and sent as a Bearer token.
    def get_with_key(url, **kwargs):
        assert kwargs["headers"] == {"Authorization": "Bearer sk-ok"}
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data": [{"id": "any-chat"}]})
    monkeypatch.setattr(httpx, "get", get_with_key)
    assert connect({"key": "sk-ok"}).model == "any-chat"


@pytest.mark.parametrize("base", ["http://example.test:8080/v1", "http://example.test:8081/v1",
                                  "http://service.test:8080/v1", "http://example.test:8080/v1?token=x"])
def test_lan_permission_is_scoped(base):
    with pytest.raises(ValueError):
        provider(base)


@pytest.mark.parametrize("rows", [[], [{"id": "one"}, {"id": "two"}]])
def test_ambiguous_model_requires_explicit_id(monkeypatch, rows):
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(
        200, request=httpx.Request("GET", url), json={"data": rows}))
    with pytest.raises(ConfigurationError):
        connect({})


@pytest.mark.parametrize("mode", ["Server", "Transcript only"])
def test_meeting_uses_local_speech_without_llm_download(monkeypatch, tmp_path, mode):
    from dalistener.transcription import MoonshineEngine
    from dalistener.dashboard.inbox_notes import LocalNotesRuntime
    monkeypatch.setattr(MoonshineEngine, "prepare", lambda self: None)
    monkeypatch.setattr(LocalNotesRuntime, "session", lambda *a, **kw: pytest.fail("no local LLM"))
    backend = SimpleNamespace(model="test-model")
    def server(opts):
        assert mode == "Server"
        return backend
    monkeypatch.setattr(worker, "connect", server)
    meeting = worker.Meeting(tmp_path, {"mode": mode, "cmd": "start"})
    with worker.contextlib.ExitStack() as stack:
        meeting.prepare(stack)
        assert isinstance(meeting.engine, MoonshineEngine)
        if mode == "Server":
            assert meeting.replies.chat.backend is backend
            assert "test-model" in meeting.label
        else:
            assert meeting.replies.chat is None


def test_server_down_keeps_transcription_and_questions(monkeypatch, tmp_path):
    from dalistener.transcription import MoonshineEngine
    monkeypatch.setattr(MoonshineEngine, "prepare", lambda self: None)
    def offline(opts):
        raise httpx.ConnectError("offline")
    events = []
    monkeypatch.setattr(worker, "connect", offline)
    monkeypatch.setattr(worker, "emit", lambda *event, **kw: events.append(event))
    meeting = worker.Meeting(tmp_path, {"mode": "Server", "cmd": "start"})
    with worker.contextlib.ExitStack() as stack:
        meeting.prepare(stack)
        assert meeting.replies.chat is None and not meeting.stop.is_set()
        meeting.replies.accept("How would you handle this?")
    assert events[-1][0] == "question"
    assert any(kind == "error" for kind, _ in events)


def test_project_option_sets_collection_on_start(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda *a, **kw: events.append((a, kw)))
    meeting = worker.Meeting(tmp_path, {"mode": "Local", "project": "  Atlas   plan ", "style": "Technical"})

    class Speech:
        def start(self, session, sources, lang):
            pass

        def accept(self, frame):
            meeting.transcript(TranscriptEvent(meeting.id, SourceKind.SYSTEM, "u1", "Hello all.",
                                               0, 900, 1, Stability.FINAL))
            meeting.stop.set()

        def stop(self):
            pass

    meeting.engine = Speech()

    def capture(stop, emit, ready):
        ready()
        emit(np.zeros(1440, dtype=np.float32))
        stop.wait(2)

    monkeypatch.setattr(worker, "resolve_source", lambda source: ("Zoom", capture))
    asyncio.run(asyncio.wait_for(meeting.capture(), timeout=3))
    item = CaptureInbox(tmp_path / "assistant.db").detail(meeting.id)
    assert item["collection"] == "Atlas plan"


def test_history_saves_and_clears_project(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    store = CaptureInbox(tmp_path / "assistant.db")
    store.start("m1", "meeting", "Meeting audio", 1.0)
    worker.history(tmp_path, {"page": "Meetings", "id": "m1", "note": "Keep this", "project": " Atlas  plan "})
    assert store.detail("m1")["collection"] == "Atlas plan"
    assert store.detail("m1")["note"] == "Keep this"
    worker.history(tmp_path, {"page": "Meetings", "id": "m1", "project": ""})
    assert CaptureInbox(tmp_path / "assistant.db").detail("m1")["collection"] == ""
    worker.history(tmp_path, {"page": "Meetings", "id": "m1", "note": "Again"})
    assert CaptureInbox(tmp_path / "assistant.db").detail("m1")["collection"] == ""
    assert CaptureInbox(tmp_path / "assistant.db").detail("m1")["note"] == "Again"


def test_meeting_list_prefixes_project(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    store = CaptureInbox(tmp_path / "assistant.db")
    store.start("m1", "meeting", "Meeting audio", 1.0)
    store.update("m1", {"collection": "Atlas"})
    store.start("m2", "meeting", "Meeting audio", 2.0)
    worker.history(tmp_path, {"page": "Meetings"})
    by_id = {item[0]: item[1] for item in events[-1][2]["items"]}
    assert by_id["m1"].startswith("[Atlas] ")
    assert not by_id["m2"].startswith("[")


def test_ask_allows_typed_text_before_speech(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text)))
    meeting = worker.Meeting(tmp_path, {"mode": "Server", "cmd": "start", "style": "Shorter"})
    meeting.replies.chat = SimpleNamespace(stream=lambda *args: iter(["Ask: ok\nDone."]))
    meeting.commands_in = [
        {"cmd": "ask", "text": "  Can we ship Friday?  ", "style": ""},
        {"cmd": "stop"},
    ]
    meeting.commands()
    assert ("question", "Can we ship Friday?") in events
    assert not [event for event in events if event == ("status", "Wait for a complete line of speech.")]
    seq, prompt = meeting.replies.pending.get_nowait()[:2]
    assert (seq, prompt) == (1, "Can we ship Friday?")


def test_blank_ask_without_speech_waits(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text)))
    meeting = worker.Meeting(tmp_path, {"mode": "Server", "cmd": "start"})
    meeting.replies.chat = SimpleNamespace(stream=lambda *args: iter([]))
    meeting.commands_in = [{"cmd": "ask", "text": "   ", "style": ""}, {"cmd": "stop"}]
    meeting.commands()
    assert ("status", "Wait for a complete line of speech.") in events


def test_blank_ask_detects_question_on_latest_final(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda *args, **kw: events.append(args))
    replies = worker.Replies({"style": "Technical"}, threading.Event())
    replies.chat = object()
    replies.lines.append("Friday is proposed. Can we ship?")
    replies.ask("")
    assert events[-1][0] == "question"
    seq, prompt, evidence, style, start_ms, retrieval_query = replies.pending.get_nowait()
    assert (seq, prompt) == (1, "Can we ship?")
    assert retrieval_query == "Can we ship?"


def test_infer_falls_back_to_generic_prompt_and_queries_recent_lines(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda *args, **kw: events.append(args))
    replies = worker.Replies({"style": "Technical"}, threading.Event())
    replies.chat = object()
    replies.accept("The export is blocked by the CSV path.", 65000)
    assert not [event for event in events if event[0] == "question"]
    replies.ask("")
    seq, prompt, evidence, style, start_ms, retrieval_query = replies.pending.get_nowait()
    assert prompt == "What should I say next about the latest discussion?"
    assert "CSV path" in evidence
    assert "CSV path" in retrieval_query


def test_split_coaching_separates_trailing_follow_up():
    body = "Friday is possible, pending QA.\n- Export tests still open.\nFollow-up: Which tests block sign-off?"
    assert worker.Replies.split_coaching(body, final=True) == \
        ("Friday is possible, pending QA.\n- Export tests still open.", "Which tests block sign-off?")
    assert worker.Replies.split_coaching("Done.\nfollow-UP:  Ready ? ", final=True) == ("Done.", "Ready ?")
    assert worker.Replies.split_coaching("Done.\n- Bullet.", final=True) == ("Done.\n- Bullet.", "")


def test_split_coaching_streaming_suppresses_partial_marker():
    assert worker.Replies.split_coaching("Done.\nFollow-", final=False) == ("Done.", "")
    assert worker.Replies.split_coaching("Done.\nFollow-up: Which tests", final=False) == ("Done.", "")
    assert worker.Replies.split_coaching("Done.\nFollow-up: Which tests?", final=False) == \
        ("Done.", "Which tests?")
    assert worker.Replies.split_coaching("Done.\nFollow-up: Which tests", final=True) == \
        ("Done.\nFollow-up: Which tests", "")


def _follow_up_backend(stream_answer):
    calls = []

    class Backend:
        def complete(self, messages, limit):
            calls.append(str(messages))
            if len(calls) == 1:
                yield stream_answer
            else:
                yield json.dumps({"checks": [
                    dict(sentence=1, state="supported", id="M1", quote="Done", gap="")]})

    return Backend


def test_follow_up_flows_through_answer_and_check(monkeypatch):
    events, done = [], threading.Event()

    def record(kind, text="", **data):
        events.append((kind, text, data))
        if kind == "answer" and data["confidence"] is not None:
            done.set()

    monkeypatch.setattr(worker, "emit", record)
    replies = worker.Replies({"style": "Shorter"}, threading.Event())
    replies.chat = Chat(_follow_up_backend("Ask: When?\nDone.\nFollow-up: Which tests block sign-off?")())
    replies.library = SimpleNamespace(retrieve=lambda q, c, s, limit=3: (c, ()))
    replies.ask("When?")
    for target in (replies.run, replies.checks):
        threading.Thread(target=target, daemon=True).start()
    assert done.wait(2)
    replies.stop.set()
    streaming = [event for event in events if event[0] == "answer" and event[2].get("confidence") is None]
    assert streaming and all(event[1] == "Done." for event in streaming)
    assert all(event[2]["follow_up"] == "Which tests block sign-off?" for event in streaming)
    checked = events[-1]
    assert checked[1] == "Done." and checked[2]["follow_up"] == "Which tests block sign-off?"


def test_duplicate_follow_up_is_dropped(monkeypatch):
    events, done = [], threading.Event()

    def record(kind, text="", **data):
        events.append((kind, text, data))
        if kind == "answer" and data["confidence"] is not None:
            done.set()

    monkeypatch.setattr(worker, "emit", record)
    replies = worker.Replies({"style": "Shorter"}, threading.Event())
    replies.chat = Chat(_follow_up_backend("Ask: Can we ship Friday?\nDone.\nFollow-up: Can we ship Friday?")())
    replies.library = SimpleNamespace(retrieve=lambda q, c, s, limit=3: (c, ()))
    replies.ask("Can we ship Friday?")
    for target in (replies.run, replies.checks):
        threading.Thread(target=target, daemon=True).start()
    assert done.wait(2)
    replies.stop.set()
    assert events[-1][2]["follow_up"] == ""


def test_stale_generation_discards_retrieval(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text)))
    retrieved = []

    class Library:
        def retrieve(self, query, context, start_ms, limit=3):
            retrieved.append(query)
            return (context, ())

    replies = worker.Replies({"style": "Technical"}, threading.Event())
    replies.library = Library()
    replies.chat = SimpleNamespace(stream=lambda *args: pytest.fail("stale generation must not stream"))
    replies.ask("First?")
    replies.generation += 1
    thread = threading.Thread(target=replies.run, daemon=True)
    thread.start()
    time.sleep(.1)
    replies.stop.set()
    thread.join(2)
    assert not retrieved

def _seed_inbox(root, pending=61):
    store = CaptureInbox(root / "captures.db")
    base = 1_700_000_000.0
    for i in range(pending):
        store.start(f"cap-{i:03d}", "src", f"Topic {i:03d}", base + i)
    store.start("kept-1", "src", "Kept one", base + 1000)
    store.update("kept-1", {"kept": True})
    return store


def test_inbox_count_only_returns_count_without_previews(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    _seed_inbox(tmp_path)
    worker.history(tmp_path, {"page": "Inbox", "count_only": True})
    assert events == [("inbox_count", "", {"count": 61})]


def test_inbox_lists_carry_count_regardless_of_query_and_offset(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    _seed_inbox(tmp_path)
    worker.history(tmp_path, {"page": "Inbox", "query": ""})
    first = events[-1]
    assert first[0] == "list" and first[2]["count"] == 61 and first[2]["more"] is True
    assert len(first[2]["items"]) == 60
    worker.history(tmp_path, {"page": "Inbox", "query": "Topic 005"})
    assert events[-1][2]["count"] == 61 and len(events[-1][2]["items"]) == 1
    worker.history(tmp_path, {"page": "Inbox", "offset": 60})
    assert events[-1][2]["count"] == 61 and len(events[-1][2]["items"]) == 1
    worker.history(tmp_path, {"page": "Meetings"})
    assert "count" not in events[-1][2]


def test_inbox_keep_preserves_note_moves_to_library_and_refreshes_count(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    store = _seed_inbox(tmp_path)
    store.update("cap-005", {"note": "important"})
    worker.history(tmp_path, {"page": "Inbox", "id": "cap-005", "keep": True, "note": "important"})
    assert events[-1] == ("kept", "", {"page": "Inbox", "id": "cap-005"})
    assert not [event for event in events if event[0] == "detail"]
    item = CaptureInbox(tmp_path / "captures.db").detail("cap-005")
    assert item["kept"] is True and item["note"] == "important"
    library = CaptureInbox(tmp_path / "captures.db").list(True, "", "", "", None, None, 0)
    assert "cap-005" in [row["id"] for row in library["items"]]
    worker.history(tmp_path, {"page": "Inbox", "count_only": True})
    assert events[-1] == ("inbox_count", "", {"count": 60})


def test_inbox_keep_truncates_note_to_existing_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "emit", lambda *args, **kw: None)
    _seed_inbox(tmp_path)
    worker.history(tmp_path, {"page": "Inbox", "id": "cap-001", "keep": True, "note": "n" * 20001})
    assert len(CaptureInbox(tmp_path / "captures.db").detail("cap-001")["note"]) == 20000


def _capture_meeting(tmp_path, monkeypatch, source=None, resolve=None, sources=None):
    readers = []

    class FakeSource(FakeSourceBase):
        def __init__(self, identity, name, reader):
            super().__init__(identity, name, reader)
            readers.append(self)

    monkeypatch.setattr(worker, "open_sound_source", FakeSource)
    monkeypatch.setattr(worker, "CaptureInbox", StoreFake)
    monkeypatch.setattr(worker, "target_gone", lambda s: False)
    monkeypatch.setattr(worker, "resolve_source", resolve or (lambda s: ("Alpha", lambda *a: None)))
    monkeypatch.setattr(worker, "scan_sources", lambda: sources or [{"kind": "auto", "name": "Zoom (auto)"}])
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start", "source": source or {"kind": "auto"}})
    meeting.engine, meeting.label = EngineFake(), "test"
    return meeting, readers


def test_source_switch_stops_old_reader_before_resolving_new(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    order = []
    labels = {"a": "Alpha", "b": "Beta"}

    def resolve(source):
        order.append(source["id"])
        return labels[source["id"]], lambda *a: None

    meeting, readers = _capture_meeting(tmp_path, monkeypatch,
                                        source={"kind": "app", "id": "a"}, resolve=resolve)

    async def run():
        task = asyncio.create_task(meeting.capture())
        while len(readers) < 1:
            await asyncio.sleep(.01)
        meeting.change_source({"kind": "app", "id": "b"}, seq=1)
        for _ in range(300):
            if any(kind == "live" and data.get("seq") == 1 for kind, _, data in events):
                break
            await asyncio.sleep(.01)
        meeting.stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(run())
    assert order == ["a", "b"]
    assert readers[0].stop.is_set()
    assert [r.name for r in readers] == ["Alpha", "Beta"]
    live = [event for event in events if event[0] == "live"]
    assert live[-1][2]["seq"] == 1 and live[-1][2]["source"] == {"kind": "app", "id": "b"}
    assert live[-1][2]["source_label"] == "Beta"
    assert meeting.engine.starts == 1 and meeting.engine.stops == 1


def test_source_switch_failure_pauses_without_retry(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    labels = {"a": "Alpha", "b": "Beta"}

    def resolve(source):
        return (labels[source["id"]], lambda *a: None) if source["id"] == "a" else None

    meeting, readers = _capture_meeting(tmp_path, monkeypatch,
                                        source={"kind": "app", "id": "a"}, resolve=resolve)

    async def run():
        task = asyncio.create_task(meeting.capture())
        while len(readers) < 1:
            await asyncio.sleep(.01)
        meeting.change_source({"kind": "app", "id": "b"}, seq=1)
        for _ in range(300):
            if any(kind == "source_failed" for kind, _, _ in events):
                break
            await asyncio.sleep(.01)
        meeting.stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(run())
    failed = [event for event in events if event[0] == "source_failed"]
    assert len(failed) == 1
    assert failed[0][2]["seq"] == 1 and failed[0][2]["source"]["id"] == "b"
    assert failed[0][1] == "Audio paused. Could not open the selected source."
    assert meeting.paused.is_set()
    assert len(readers) == 1  # no fallback or reopening while failed
    assert meeting.engine.starts == 1 and meeting.engine.stops == 1


def test_source_retry_and_return_resume_without_restart(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    labels = {"a": "Alpha", "b": "Beta"}

    def resolve(source):
        return labels[source["id"]], lambda *a: None

    meeting, readers = _capture_meeting(tmp_path, monkeypatch,
                                        source={"kind": "app", "id": "a"}, resolve=resolve)

    async def run():
        task = asyncio.create_task(meeting.capture())
        while len(readers) < 1:
            await asyncio.sleep(.01)
        meeting.change_source({"kind": "app", "id": "b"}, seq=1)
        while len(readers) < 2:
            await asyncio.sleep(.01)
        meeting.paused.set()  # simulate failed pause
        meeting.change_source({"kind": "app", "id": "a"}, seq=2)
        meeting.paused.clear()
        while len(readers) < 3:
            await asyncio.sleep(.01)
        meeting.stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(run())
    assert [r.name for r in readers] == ["Alpha", "Beta", "Alpha"]
    assert meeting.engine.starts == 1 and meeting.engine.stops == 1


def test_source_command_registers_request_without_resolving(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only"})
    meeting.commands_in = [
        {"cmd": "source", "source": {"kind": "app", "id": "b2", "name": "Chrome"}, "seq": 1},
        {"cmd": "source", "source": {"kind": "bogus"}, "seq": 2},
        {"cmd": "stop"},
    ]
    meeting.commands()
    assert meeting.source == {"kind": "app", "id": "b2", "name": "Chrome"}
    assert meeting.source_seq == 1
    # The bogus kind is rejected; no resolve or open happens for it.
    assert ("status", "Unknown audio source.") in [(k, t) for k, t, _ in events]


def test_source_command_resume_leaves_failed_pause(monkeypatch, tmp_path):
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only"})
    meeting.paused.set()
    meeting.commands_in = [
        {"cmd": "source", "source": {"kind": "app", "id": "b2"}, "seq": 1, "resume": True},
        {"cmd": "stop"},
    ]
    meeting.commands()
    assert not meeting.paused.is_set()
    assert meeting.source == {"kind": "app", "id": "b2"}


def test_ready_timeout_fails_explicit_source(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))

    class NeverReady:
        def wait(self, timeout=None):
            return False

    class SlowSource(FakeSourceBase):
        def __init__(self, identity, name, reader):
            super().__init__(identity, name, reader)
            self.ready = NeverReady()

    monkeypatch.setattr(worker, "open_sound_source", SlowSource)
    monkeypatch.setattr(worker, "CaptureInbox", StoreFake)
    monkeypatch.setattr(worker, "target_gone", lambda s: False)
    monkeypatch.setattr(worker, "resolve_source", lambda s: ("Beta", lambda *a: None))
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start",
                                        "source": {"kind": "app", "id": "b", "name": "Beta"}})
    meeting.engine, meeting.label = EngineFake(), "test"

    async def run():
        task = asyncio.create_task(meeting.capture())
        # Use a non-zero seq so the explicit-switch failure path is taken.
        meeting.change_source({"kind": "app", "id": "b", "name": "Beta"}, seq=1)
        for _ in range(300):
            if any(kind == "source_failed" for kind, _, _ in events):
                break
            await asyncio.sleep(.01)
        meeting.stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(run())
    failed = [event for event in events if event[0] == "source_failed"]
    assert failed and failed[0][1] == "Audio paused. Could not open Beta."
    assert meeting.paused.is_set()


def test_question_emits_without_chat(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    replies = worker.Replies({"style": "Technical"}, threading.Event())
    replies.chat = None
    replies.accept("Can we ship Friday?")
    assert [event[0] for event in events if event[0] == "question"] == ["question"]


def test_answer_final_flag_on_terminal_paths(monkeypatch):
    events = []
    replies = worker.Replies({"style": "Technical"}, threading.Event())

    def record(kind, text="", **data):
        events.append((kind, text, data))
        if kind == "answer" and data.get("final"):
            replies.stop.set()

    monkeypatch.setattr(worker, "emit", record)
    replies.chat = SimpleNamespace(stream=lambda *args: iter(["Done."]))
    replies.ask("Ship?")
    replies.run()
    answers = [event for event in events if event[0] == "answer"]
    assert answers and answers[-1][2].get("final") is True


def test_answer_failed_on_stream_exception(monkeypatch):
    events = []
    replies = worker.Replies({"style": "Technical"}, threading.Event())

    def record(kind, text="", **data):
        events.append((kind, text, data))
        if kind in ("answer_failed", "error"):
            replies.stop.set()

    monkeypatch.setattr(worker, "emit", record)

    def bad_stream(*args):
        yield "partial"
        raise ValueError("boom")

    replies.chat = SimpleNamespace(stream=bad_stream)
    replies.ask("Ship?")
    replies.run()
    assert any(kind == "answer_failed" for kind, _, _ in events)
    assert not any(kind == "error" and "Answer failed" in text for kind, text, _ in events)


def test_provider_allows_trusted_lan_hosts_over_http():
    for host in ("z440", "basalt-3090"):
        assert provider(f"http://{host}:8080/v1")[0] == f"http://{host}:8080/v1"
        assert provider(f"http://{host}/v1")[0] == f"http://{host}/v1"
    # Other LAN hosts stay restricted to HTTPS.
    with pytest.raises(ConfigurationError):
        provider("http://other-pc:8080/v1")


def test_api_key_allowed_on_default_base(monkeypatch):
    seen = {}

    def get(url, **kwargs):
        seen.update(kwargs)
        return httpx.Response(200, request=httpx.Request("GET", url),
                              json={"data": [{"id": "m1"}]})

    monkeypatch.setattr(httpx, "get", get)
    backend = connect({"key": "sk-test"})
    assert backend.model == "m1"
    assert seen["headers"] == {"Authorization": "Bearer sk-test"}

    # The key is sent on chat completions too, and a saved key is reused.
    from contextlib import contextmanager

    @contextmanager
    def stream(method, url, **kwargs):
        seen.clear()
        seen.update(kwargs)
        chunks = ['data: {"choices":[{"delta":{"content":"Hi"}}]}', "data: [DONE]"]
        yield SimpleNamespace(raise_for_status=lambda: None, headers={}, iter_lines=lambda: chunks)

    monkeypatch.setattr("httpx.stream", stream)
    list(backend.complete([{"role": "user", "content": "Hi?"}], 10))
    assert seen["headers"] == {"Authorization": "Bearer sk-test"}


def test_validate_connection_failure_is_safe(monkeypatch):
    def offline(opts):
        raise httpx.ConnectError("Name or service not known: z440")
    monkeypatch.setattr(worker, "connect", offline)
    with pytest.raises(ConfigurationError) as exc:
        worker.validate({"base": "http://z440:8080/v1"})
    assert "Could not reach" in str(exc.value)
    # The raw transport error and endpoint never leak into the message.
    assert "z440" not in str(exc.value) and "ConnectError" not in str(exc.value)


def test_validate_settings_error_unchanged(monkeypatch):
    with pytest.raises(ConfigurationError) as exc:
        worker.validate({"base": "http://other-pc:8080/v1"})
    assert "HTTPS" in str(exc.value)


def test_validate_wraps_all_connection_errors(monkeypatch):
    """Regression: the frozen worker leaked raw httpx.ConnectError from the
    chat step when a trusted LAN host resolved but was unreachable."""
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text)))

    class BrokenChat:
        def stream(self, *args, **kwargs):
            raise OSError("FileNotFoundError from frozen bundle")
            yield  # make it a generator

    monkeypatch.setattr(worker, "connect", lambda opts: SimpleNamespace(model="test"))
    monkeypatch.setattr(worker, "Chat", lambda backend: BrokenChat())
    with pytest.raises(ConfigurationError) as exc:
        worker.validate({"base": "http://z440:8080/v1", "model": "test"})
    assert "Could not reach" in str(exc.value)
    assert "FileNotFoundError" not in str(exc.value)


def test_validate_success_path(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text)))
    monkeypatch.setattr(worker, "connect", lambda opts: SimpleNamespace(model="qwen4"))
    monkeypatch.setattr(worker, "Chat", lambda backend: SimpleNamespace(
        stream=lambda *a, **kw: iter(["Hello"])))
    monkeypatch.setattr(worker, "remember_key", lambda opts: None)
    worker.validate({"base": "http://127.0.0.1:8083/v1", "model": "qwen4"})
    assert events == [("status", "Connected to qwen4. Speech stays on this PC.")]


def test_validate_empty_answer(monkeypatch):
    monkeypatch.setattr(worker, "emit", lambda *a, **kw: None)
    monkeypatch.setattr(worker, "connect", lambda opts: SimpleNamespace(model="test"))
    monkeypatch.setattr(worker, "Chat", lambda backend: SimpleNamespace(
        stream=lambda *a, **kw: iter([""])))
    with pytest.raises(ConfigurationError) as exc:
        worker.validate({"base": "http://127.0.0.1:8083/v1", "model": "test"})
    assert "No answer received" in str(exc.value)


@pytest.mark.skipif(not (Path(__file__).resolve().parents[1] / "dist/DaListenerNative/worker/DaListenerWorker.exe").exists(),
                    reason="frozen worker not built")
def test_frozen_worker_validate_does_not_crash(tmp_path):
    """Regression: a stale PyInstaller bundle leaked FileNotFoundError from
    the httpx path. The frozen worker must handle validate safely."""
    import subprocess
    exe = Path(__file__).resolve().parents[1] / "dist/DaListenerNative/worker/DaListenerWorker.exe"
    env = os.environ.copy()
    env["DALISTENER_DATA_DIR"] = str(tmp_path)
    proc = subprocess.run(
        [str(exe)],
        input=json.dumps({"cmd": "validate", "base": "http://127.0.0.1:8083/v1",
                          "model": "qwen4", "mode": "Server"}) + "\n",
        capture_output=True, text=True, timeout=15, env=env,
    )
    # Must not crash with a raw exception type name.
    assert "FileNotFoundError" not in proc.stdout
    assert "ModuleNotFoundError" not in proc.stdout
    # Should either succeed or give a safe ConfigurationError message.
    events = [json.loads(line) for line in proc.stdout.strip().split("\n") if line.strip()]
    kinds = [e["kind"] for e in events]
    assert "status" in kinds or "error" in kinds
