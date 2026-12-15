import asyncio
import httpx
import json
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from dalistener.assistant import Chat, question
from dalistener.answer_provider import DEFAULT_BASE, ChatCompletions, ConfigurationError, connect, provider
from dalistener import native_worker as worker
from dalistener.dashboard import windows_audio
from dalistener.dashboard.capture_inbox import CaptureInbox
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
    zoom = object()
    monkeypatch.setattr(worker, "selected_zoom", lambda: zoom)

    def capture(source, stop, emit, ready):
        assert source is zoom
        ready()
        emit(np.zeros(1440, dtype=np.float32))
        stop.wait(2)
    monkeypatch.setattr(windows_audio, "capture_process", capture)
    asyncio.run(asyncio.wait_for(meeting.capture(zoom), timeout=3))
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
