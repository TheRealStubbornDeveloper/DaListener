"""Regression checks for the offline meeting replay exporter."""
import json
from pathlib import Path
import runpy

import pytest

REPLAY = Path(__file__).resolve().parents[1] / "scripts" / "replay-recording.py"


def test_unsafe_transcript_is_inert_and_safely_linked(tmp_path):
    module = runpy.run_path(str(REPLAY))
    video = tmp_path / "Call #1.mp4"
    video.write_bytes(b"sample")
    out = tmp_path / "results"
    out.mkdir()
    attack = "</script><script>bad()</script>"
    data = {"lines": [dict(text="Vlad, " + attack, start=65000, answers={"Shorter": attack})]}
    module["render"](video, out, data, "Test")
    markup = (out / "DaListener.html").read_text(encoding="utf-8")
    assert attack not in markup
    assert 'connect-src \'none\'' in markup
    payload = markup.split('type="application/json">')[1].split("</script>")[0]
    replay = json.loads(payload)
    assert replay["src"] == "../Call%20%231.mp4"
    assert replay["lines"][0]["mention"] == "Vlad"
    assert replay["lines"][0]["answers"]["Shorter"] == attack
    assert (out / "Transcript.txt").read_text(encoding="utf-8").startswith("01:05  Vlad, ")


def test_no_speech(tmp_path):
    with pytest.raises(ValueError, match="No finalized speech"):
        runpy.run_path(str(REPLAY))["render"](tmp_path, tmp_path, {"lines": []}, "Silent")


def test_replay_suggestions_use_prior_text_only_and_resume(tmp_path, monkeypatch):
    module = runpy.run_path(str(REPLAY))
    calls = []

    class Backend:
        model = "fixture"

        def complete(self, messages, limit):
            calls.append(messages[-1]["content"])
            yield "test"
            yield " reply"

    monkeypatch.setitem(module["suggest"].__globals__, "connect", lambda opts: Backend())
    data = {"lines": [{"text": "Prior context"}, {"text": "How?", "question": "How?"},
                      {"text": "Future information"}]}
    for _ in range(2):
        module["suggest"](data, tmp_path / "cache.json")
    assert len(calls) == 3
    assert all("Prior context" in c and "Future" not in c for c in calls)
    assert data["lines"][1]["answers"]["Shorter"] == "test reply"
