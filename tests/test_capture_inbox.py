import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from dalistener.dashboard import background_capture
from dalistener.dashboard.background_capture import AppChoice, BackgroundCapture, ListeningSettings
from dalistener.dashboard.capture_inbox import CaptureInbox
from dalistener.dashboard.inbox_notes import LocalNotesRuntime, MODEL, NoteAnswer
from dalistener.dashboard.server import create_app
from dalistener.dashboard.windows_audio import AppSource
from dalistener.models import SourceKind, Stability, TranscriptEvent


def line(capture_id, text, start, revision=1, stability=Stability.FINAL):
    return TranscriptEvent(
        capture_id, SourceKind.SYSTEM, str(start), text, start, start + 1000, revision, stability,
    )


def test_inbox_survives_restart_and_expires_unreviewed_text(tmp_path):
    path = tmp_path / "captures.db"
    inbox = CaptureInbox(path)
    old = time.time() - 8 * 86_400
    for capture_id in ("keep", "expire"):
        inbox.start(capture_id, "teams", "Teams", old)
        event = line(capture_id, "Keep this sentence", 0)
        assert inbox.save_line(event, event.utterance_id, 0)
    inbox.update("keep", {"kept": True})
    recovered = CaptureInbox(path)
    recovered.recover()
    assert recovered.expire(7) == 1
    item = recovered.detail("keep")
    assert item["ended"]
    assert item["lines"][0]["text"] == "Keep this sentence"
    assert not recovered.list(False, "", "", "", None, None, 0)["items"]


def test_review_routes_trim_search_notes_and_export(tmp_path, monkeypatch):
    app = create_app(tmp_path)
    context = app.state.context
    def answer(_server, _token, prompt):
        assert "unrelated clip" not in prompt
        assert "10 minutes before the camera" in prompt
        return NoteAnswer(summary="The project was approved.", summary_lines=[1, 999],
                          highlights=[999], decisions=[1, 2], action_items=[2, 3])

    monkeypatch.setattr(context.capture_notes.runtime, "_complete", answer)
    monkeypatch.setattr(context.capture_notes.runtime, "run", lambda lines:
                        LocalNotesRuntime._summarize(context.capture_notes.runtime, "", "", "CPU", lines))
    inbox = context.capture.inbox
    now = time.time()
    inbox.start("example", "teams", "Microsoft Teams", now)
    for event in (
        line("example", "This unrelated clip is private.", 0),
        line("example", "We approved the project.", 2000),
        line("example", "10 minutes before the camera.", 3000),
        line("example", "I will send the report.", 4000),
    ):
        assert inbox.save_line(event, event.utterance_id, 0)
    assert not inbox.save_line(line("example", "Overwrite a final line", 0, revision=2), "0", 0)
    inbox.finish("example", now + 5)

    with TestClient(app, follow_redirects=False) as client:
        assert client.get("/api/v1/captures").status_code == 401
        assert client.get("/api/v1/listening").status_code == 401
        assert client.get(f"/auth/exchange?token={context.launch_token}").status_code == 303
        assert client.get("/api/v1/listening").json()["settings"]["enabled"] is False
        assert client.get("/api/v1/captures?source=teams").json()["items"][0]["source_name"] == "Microsoft Teams"
        assert client.post("/api/v1/captures/example/notes").status_code == 400
        invalid = client.patch("/api/v1/captures/example", json={"trim_start": 60_000, "trim_end": 61_000})
        assert invalid.status_code == 400
        kept = client.patch("/api/v1/captures/example", json={
            "kept": True, "title": "Project meeting", "collection": "Project", "tags": ["planning", "planning"],
            "note": "My note", "trim_start": 1500, "trim_end": 5500,
        })
        assert kept.status_code == 200
        assert kept.json()["tags"] == ["planning"]
        assert len(kept.json()["lines"]) == 3
        assert not client.get("/api/v1/captures?kept=true&q=private").json()["items"]
        filtered = client.get(f"/api/v1/captures?kept=true&collection=Project&since={now - 1}&before={now + 1}")
        assert filtered.json()["items"][0]["title"] == "Project meeting"
        assert client.post("/api/v1/captures/example/notes").status_code == 202
        for _ in range(25):
            job = client.get("/api/v1/captures/example/notes/status").json()
            if job["state"] in {"ready", "error"}:
                break
            time.sleep(.01)
        assert job["state"] == "ready"
        generated = client.get("/api/v1/captures/example").json()["generated"]
        assert generated["model"] == MODEL and generated["device"] == "CPU"
        assert "project" in generated["summary"]
        assert len(generated["summary_sources"]) == 1 and generated["highlights"] == []
        assert [note["utterance_id"] for note in generated["decisions"]] == ["2000"]
        assert [note["start_ms"] for note in generated["action_items"]] == [4000]
        export = client.get("/api/v1/captures/example/export")
        assert "My note" in export.text and "I will send the report." in export.text
        assert "unrelated clip" not in export.text
        assert client.delete("/api/v1/captures/example").status_code == 200
        assert client.get("/api/v1/captures/example").status_code == 404


def test_selected_apps_are_stable_across_processes_and_never_fall_back(tmp_path, monkeypatch):
    monkeypatch.setattr(background_capture, "process_loopback_available", lambda: True)
    service = BackgroundCapture(tmp_path, lambda *_args: None)
    teams_id = "a" * 24
    other = AppSource("b" * 24, "Browser", 20, 2, True)
    teams = AppSource(teams_id, "Teams", 10, 1, True)
    output = SimpleNamespace(id="speakers", name="Speakers", is_default=True)
    service.configure(ListeningSettings(mode="apps", applications=[AppChoice(id=teams_id, name="Teams")]))
    assert list(service._desired_sources([teams, other], False, [output], None)) == ["app:10:1"]
    assert service._desired_sources([other], True, [output], None) == {}

    restored = BackgroundCapture(tmp_path, lambda *_args: None)
    relaunched = AppSource(teams_id, "Teams", 30, 5, True)
    assert list(restored._desired_sources([other, relaunched], False, [output], None)) == ["app:30:5"]
    monkeypatch.setattr(background_capture, "process_loopback_available", lambda: False)
    assert restored._desired_sources([other], True, [output], None) == {}
    restored.configure(ListeningSettings(mode="all"))
    assert list(restored._desired_sources([], True, [output], None)) == ["output:speakers"]
