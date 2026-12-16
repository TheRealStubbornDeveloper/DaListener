from types import SimpleNamespace

from dalistener.dashboard.capture_inbox import CaptureInbox
from dalistener.library import CHUNK_LINES, MIN_SCORE, TranscriptLibrary, chunk_lines


def test_chunk_lines_groups_consecutive_finals():
    lines = [f"line {index}" for index in range(7)]
    chunks = chunk_lines(lines)
    assert chunks[0] == "line 0 line 1 line 2"
    assert chunks[-1] == "line 6"
    assert len(chunks) == 3 and CHUNK_LINES == 3


def _capture(store, cid, started, lines, title=""):
    store.start(cid, "meeting", "Meeting audio", started)
    if title:
        store.update(cid, {"title": title})
    for index, text in enumerate(lines):
        key = f"{cid}-{index}"
        store.save_line(SimpleNamespace(session_id=cid, utterance_id=key, start_ms=index * 1000,
                                        end_ms=index * 1000 + 900, revision=1,
                                        stability="final", text=text), key, 0)


def test_near_duplicate_passes_and_unrelated_fails(tmp_path):
    store = CaptureInbox(tmp_path / "assistant.db")
    _capture(store, "a", 1.0, ["We should ship the invoice export before Friday.",
                               "The CSV path needs one more test pass."], title="Q3 planning")
    _capture(store, "b", 2.0, ["The design candidate starts on Monday.",
                               "Two interviews are still open."], title="Hiring")
    library = TranscriptLibrary(tmp_path / "assistant.db")
    near = library.search("ship the invoice export before Friday")
    assert near and near[0].score >= MIN_SCORE
    far = library.search("design candidate salary expectations")
    assert not far or far[0].score < MIN_SCORE
    assert library.search("quarterly payroll forecast") == []


def test_search_excludes_the_live_capture_and_orders_top_three(tmp_path):
    store = CaptureInbox(tmp_path / "assistant.db")
    for index in range(4):
        _capture(store, f"old{index}", float(index),
                 ["The invoice export is blocked by the CSV path."], title=f"Old {index}")
    _capture(store, "live", 9.0, ["The invoice export is blocked by the CSV path."], title="Live")
    results = TranscriptLibrary(tmp_path / "assistant.db", exclude="live").search(
        "invoice export blocked CSV path", limit=3)
    assert results and len(results) == 3
    assert all(result.capture != "Live" for result in results)
    assert results[0].score >= results[-1].score


def test_search_omits_snippets_below_the_gate(tmp_path):
    store = CaptureInbox(tmp_path / "assistant.db")
    _capture(store, "a", 1.0, ["The invoice export is blocked by the CSV path."], title="Q3 planning")
    library = TranscriptLibrary(tmp_path / "assistant.db")
    assert [snippet.score for snippet in library.search("invoice export csv path")] == [1.0]
    assert library.search("invoice payroll forecast") == []


def test_contractions_do_not_count_as_content(tmp_path):
    store = CaptureInbox(tmp_path / "assistant.db")
    _capture(store, "a", 1.0, ["The invoice export is blocked by the CSV path."], title="Q3 planning")
    library = TranscriptLibrary(tmp_path / "assistant.db")
    assert library.search("what's the invoice export blocked by?")[0].score >= MIN_SCORE


def test_empty_library_returns_nothing(tmp_path):
    CaptureInbox(tmp_path / "assistant.db")
    assert TranscriptLibrary(tmp_path / "assistant.db").search("anything") == []
