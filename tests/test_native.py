import asyncio
import httpx
import json
import queue
import threading
import time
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
    monkeypatch.setattr(worker, "CaptureInbox", StoreFake)
    monkeypatch.setattr(worker, "target_gone", lambda source: False)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only", "cmd": "start",
                                        "source": {"kind": "app", "id": "a"}})
    meeting.engine = EngineFake()
    meeting.label = "test"

    async def run():
        task = asyncio.create_task(meeting.capture())
        while not readers:
            await asyncio.sleep(.01)
        meeting.change_source({"kind": "app", "id": "b"})
        while len(meeting.store.updates) < 2:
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
    monkeypatch.setattr(worker, "resolve_source", lambda source: ("Chrome", lambda *a: None)
                        if source.get("id") == "b2" else None)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only"})
    meeting.commands_in = [
        {"cmd": "sources"},
        {"cmd": "source", "source": {"kind": "app", "id": "b2", "name": "Chrome"}},
        {"cmd": "source", "source": {"kind": "app", "id": "zz"}},
        {"cmd": "stop"},
    ]
    meeting.commands()
    kinds = [(kind, text) for kind, text, _ in events]
    assert kinds[0][0] == "sources" and kinds[0][1] == ""
    assert ("status", "Switching audio…") in kinds
    assert ("status", "That application is not playing audio.") in kinds
    assert meeting.source == {"kind": "app", "id": "b2", "name": "Chrome"}


def test_sources_command_lists_items(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))
    monkeypatch.setattr(worker, "scan_sources",
                        lambda: [{"kind": "auto", "id": "", "pid": 0, "name": "Zoom (auto)"}])
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only"})
    meeting.commands_in = [{"cmd": "sources"}, {"cmd": "stop"}]
    meeting.commands()
    assert events[0] == ("sources", "", {"items": [{"kind": "auto", "id": "", "pid": 0, "name": "Zoom (auto)"}]})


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
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: None)

    class Backend:
        def complete(self, messages, limit):
            yield "billing migration"

    replies = worker.Replies({"style": "Shorter"}, threading.Event())
    replies.chat = Chat(Backend())
    replies.note_topic(["we need the invoice export"])
    assert replies.topic_queue.qsize() == 1
    replies.note_topic(["the csv path is blocked"])
    assert replies.topic_queue.qsize() == 1


def test_local_topic_words():
    replies = worker.Replies({"style": "Shorter"}, threading.Event())
    assert replies.topic_now(["We need the invoice export.", "The invoice export is blocked."]) == \
        "invoice export need"


def test_parse_splits_ask_and_flags_abstain():
    snippet = Snippet(0.94, "Q3 planning", 1.0, "ship the export")
    assert worker.Replies.parse("Ask: Can we ship?\nYes if the test passes.", ()) == \
        ("Can we ship?", "Yes if the test passes.", "meeting")
    assert worker.Replies.parse("ABSTAIN", ()) == \
        ("", "Not enough context yet. I'll answer once the meeting covers it.", "abstain")
    assert worker.Replies.parse("Yes.", (snippet,))[2] == "library"
    assert worker.Replies.parse("Ask: Can we ship? Yes.", ()) == \
        ("", "Ask: Can we ship? Yes.", "meeting")
    assert worker.Replies.parse("Abstain if you have a conflict.", ()) == \
        ("", "Abstain if you have a conflict.", "meeting")
    assert worker.Replies.parse("Ask: Can we ship?\nABSTAIN", ())[2] == "abstain"


def test_run_emits_parsed_answer_with_library_fields(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text, data)))

    class Backend:
        def complete(self, messages, limit):
            yield "Ask: Can we ship?\n"
            yield "Yes, if the test passes."

    class Library:
        def search(self, prompt):
            return [Snippet(0.95, "Q3 planning", 1.0, "ship the export")]

    replies = worker.Replies({"style": "Shorter"}, threading.Event())
    replies.chat = Chat(Backend())
    replies.library = Library()
    replies.generation = 1
    replies.pending.put_nowait((1, "Can we ship?", "context", "Shorter"))
    thread = threading.Thread(target=replies.run, daemon=True)
    thread.start()
    for _ in range(150):
        if any(event[0] == "answer" and event[2].get("confidence") == "library" for event in events):
            break
        time.sleep(.02)
    replies.stop.set()
    thread.join(2)
    answer = [event for event in events if event[0] == "answer"][-1]
    assert answer[1] == "Yes, if the test passes."
    assert answer[2]["ask"] == "Can we ship?"
    assert answer[2]["source"] == "Q3 planning" and answer[2]["score"] == 0.95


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


def test_source_command_survives_scan_failure(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text)))
    def explode(source):
        raise OSError("audio service unavailable")
    monkeypatch.setattr(worker, "resolve_source", explode)
    meeting = worker.Meeting(tmp_path, {"mode": "Transcript only"})
    meeting.commands_in = [{"cmd": "source", "source": {"kind": "app", "id": "b2"}}, {"cmd": "stop"}]
    meeting.commands()
    assert ("status", "Cannot check audio sources right now.") in [(k, t) for k, t in events]
    assert meeting.source == {"kind": "auto"}


def test_inbox_allows_source_name_update(tmp_path):
    store = CaptureInbox(tmp_path / "assistant.db")
    store.start("cap", "meeting", "Meeting audio", 1.0)
    store.update("cap", {"source_name": "Chrome"})
    assert store.detail("cap")["source_name"] == "Chrome"


def test_replies_uses_configured_names(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda *event: events.append(event))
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


def test_question_queue_is_bounded_and_isolated(monkeypatch):
    events = []
    monkeypatch.setattr(worker, "emit", lambda *a: events.append(a))
    a, b = [worker.Replies({"style": "Technical"}, threading.Event()) for _ in range(2)]
    a.chat = Chat(ChatCompletions("", ""))
    for line in ["Any thoughts?", "any thoughts", "How can we help?"]:
        a.accept(line)
    assert len(events) == 2
    assert a.pending.get_nowait()[1] == "How can we help?"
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
    monkeypatch.setattr(worker, "emit", lambda *a: events.append(a))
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
            pass
    meeting.engine = Speech()

    def capture(stop, emit, ready):
        ready()
        emit(np.zeros(1440, dtype=np.float32))
        stop.wait(2)
    monkeypatch.setattr(worker, "resolve_source", lambda source: ("Zoom", capture))
    asyncio.run(asyncio.wait_for(meeting.capture(), timeout=3))
    assert not (tmp_path / "captures.db").exists()
    item = CaptureInbox(tmp_path / "assistant.db").detail(meeting.id)
    assert item["ended"] and len(item["lines"]) == 1
    assert item["lines"][0]["text"] == "How do we start?"
    worker.history(tmp_path, {"page": "Meetings", "id": meeting.id, "note": "Keep this"})
    assert events[-1][1]["note"] == "Keep this"


def test_server_autodiscovery_and_manual_override(monkeypatch):
    def get(url, **kwargs):
        assert url == "http://llm.lan:8080/v1/models"
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"] and not kwargs["headers"]
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data": [{"id": "any-chat"}]})
    monkeypatch.setattr(httpx, "get", get)
    assert connect({}).model == "any-chat"
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: pytest.fail("manual override must skip discovery"))
    assert connect({"base": DEFAULT_BASE + "/", "model": "custom"}).model == "custom"
    with pytest.raises(ConfigurationError):
        connect({"key": "never-send-this"})


@pytest.mark.parametrize("base", [DEFAULT_BASE + "/bad", "http://llm.lan:8081/v1",
                                  "http://llm.lan.test:8080/v1", "http://llm.lan:8080/v1?token=x"])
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
    monkeypatch.setattr(worker, "emit", lambda *event: events.append(event))
    meeting = worker.Meeting(tmp_path, {"mode": "Server", "cmd": "start"})
    with worker.contextlib.ExitStack() as stack:
        meeting.prepare(stack)
        assert meeting.replies.chat is None and not meeting.stop.is_set()
        meeting.replies.accept("How would you handle this?")
    assert events[-1][0] == "question"
    assert any(kind == "error" for kind, _ in events)
