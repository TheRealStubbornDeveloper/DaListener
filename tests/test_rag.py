import math
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from dalistener import native_worker as worker
from dalistener.dashboard.capture_inbox import CaptureInbox
from dalistener.rag import MeetingRetriever


def unit(axis, value=1.0):
    vector = np.zeros(384, dtype=np.float32)
    vector[axis] = value
    return vector / np.linalg.norm(vector)


def with_cosine(query, cosine, axis):
    vector = cosine * query + math.sqrt(max(0.0, 1.0 - cosine * cosine)) * unit(axis)
    return vector / np.linalg.norm(vector)


class FakeEncoder:
    def __init__(self, vectors):
        self.vectors = vectors
        self.encoded = []

    def encode(self, texts):
        self.encoded.extend(texts)
        return np.array([self.vectors.get(text, unit(300)) for text in texts], dtype=np.float32)


def capture(store, cid, lines, title="", collection=""):
    store.start(cid, "meeting", "Meeting audio", 1.0)
    if title:
        store.update(cid, {"title": title})
    if collection:
        store.update(cid, {"collection": collection})
    for index, text in enumerate(lines):
        key = f"{cid}-{index}"
        store.save_line(SimpleNamespace(session_id=cid, utterance_id=key, start_ms=index * 1000,
                                        end_ms=index * 1000 + 900, revision=1,
                                        stability="final", text=text), key, 0)


def test_same_project_beats_qualifying_other_with_higher_similarity(tmp_path):
    query = "When can we ship the export?"
    vectors = {query: unit(0)}
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "atlas-c", ["The export is blocked by the CSV path.", "We need one more test pass.",
                               "QA will confirm the fix on Friday."], title="Export plan", collection="Atlas")
    capture(store, "other-c", ["The payroll audit starts on Monday.", "HR reviews the vendors.",
                               "Finance confirms the report."], title="Payroll", collection="Other")
    vectors["The export is blocked by the CSV path. We need one more test pass. QA will confirm the fix on Friday."] = with_cosine(unit(0), 0.62, 1)
    vectors["The payroll audit starts on Monday. HR reviews the vendors. Finance confirms the report."] = with_cosine(unit(0), 0.95, 2)
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "Atlas", encoder=FakeEncoder(vectors))
    retriever.sync()
    context, snippets = retriever.retrieve(query, "", 999000)
    assert len(snippets) == 1
    assert snippets[0].capture.startswith("Atlas")


def test_weak_same_project_allows_other_with_visible_provenance(tmp_path):
    query = "When can we ship the export?"
    vectors = {query: unit(0)}
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "atlas-c", ["The export is blocked by the CSV path.", "We need one more test pass.",
                               "QA will confirm the fix on Friday."], title="Export plan", collection="Atlas")
    capture(store, "other-c", ["The payroll audit starts on Monday.", "HR reviews the vendors.",
                               "Finance confirms the report."], title="Payroll", collection="Other")
    vectors["The export is blocked by the CSV path. We need one more test pass. QA will confirm the fix on Friday."] = with_cosine(unit(0), 0.5, 1)
    vectors["The payroll audit starts on Monday. HR reviews the vendors. Finance confirms the report."] = with_cosine(unit(0), 0.9, 2)
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "Atlas", encoder=FakeEncoder(vectors))
    retriever.sync()
    context, snippets = retriever.retrieve(query, "", 999000)
    assert len(snippets) == 1
    assert snippets[0].capture.startswith("Other") and "Payroll" in snippets[0].capture


def test_blank_project_searches_all_prior_meetings(tmp_path):
    query = "When can we ship the export?"
    vectors = {query: unit(0)}
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "atlas-c", ["The export is blocked by the CSV path.", "We need one more test pass.",
                               "QA will confirm the fix on Friday."], title="Export plan", collection="Atlas")
    capture(store, "other-c", ["The payroll audit starts on Monday.", "HR reviews the vendors.",
                               "Finance confirms the report."], title="Payroll", collection="Other")
    vectors["The export is blocked by the CSV path. We need one more test pass. QA will confirm the fix on Friday."] = with_cosine(unit(0), 0.8, 1)
    vectors["The payroll audit starts on Monday. HR reviews the vendors. Finance confirms the report."] = with_cosine(unit(0), 0.75, 2)
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "", encoder=FakeEncoder(vectors))
    retriever.sync()
    context, snippets = retriever.retrieve(query, "", 999000)
    assert [snippet.capture.split(" · ")[0] for snippet in snippets] == ["Atlas", "Other"]


def test_below_both_gates_returns_nothing(tmp_path):
    query = "When can we ship the export?"
    vectors = {query: unit(0)}
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "atlas-c", ["The export is blocked by the CSV path.", "We need one more test pass.",
                               "QA will confirm the fix on Friday."], title="Export plan", collection="Atlas")
    vectors["The export is blocked by the CSV path. We need one more test pass. QA will confirm the fix on Friday."] = with_cosine(unit(0), 0.55, 1)
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "Atlas", encoder=FakeEncoder(vectors))
    retriever.sync()
    context, snippets = retriever.retrieve(query, "Recent context line.", 999000)
    assert snippets == () and context == "Recent context line."


def test_lexical_hit_needs_no_embeddings(tmp_path):
    query = "The export is blocked by the CSV path. We need one more test pass. QA will confirm the fix on Friday."
    vectors = {query: unit(5)}
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "atlas-c", ["The export is blocked by the CSV path.", "We need one more test pass.",
                               "QA will confirm the fix on Friday."], title="Export plan", collection="Atlas")
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "Atlas", encoder=FakeEncoder(vectors))
    retriever.sync()
    context, snippets = retriever.retrieve(query, "", 999000)
    assert len(snippets) == 1 and snippets[0].score >= 0.9


def test_current_fact_beyond_40_finals_recovered_as_meeting(tmp_path):
    lines = [f"Routine discussion item number {index} about scheduling." for index in range(45)]
    lines[39] = "The export is blocked by the CSV path."
    lines[40] = "We need one more test pass for the CSV path."
    lines[41] = "QA will confirm the fix on Friday."
    chunks = [" ".join(lines[index:index + 3]) for index in range(0, 45, 3)]
    vectors = {"What blocks the export?": unit(0)}
    vectors.update({chunk: with_cosine(unit(0), 0.3, 3) for chunk in chunks})
    vectors[chunks[13]] = unit(0)
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "", encoder=FakeEncoder(vectors))
    for index, text in enumerate(lines):
        retriever.add_final(f"u{index}", index * 1000, text)
    retriever.drain()
    context, snippets = retriever.retrieve("What blocks the export?", "43:00  Latest line stays.", 44000)
    assert snippets == ()
    assert context.index("The export is blocked by the CSV path.") < context.index("Latest line stays.")


def test_latest_correction_wins_and_replaces_draft_once(tmp_path):
    chunk = "The export is blocked by the CSV path. We need one more test pass for QA. Ship date moved to Monday."
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "",
                                 encoder=FakeEncoder({chunk: unit(1)}))
    retriever.add_final("u0", 0, "The export is blocked by the CSV path.")
    retriever.add_final("u1", 1000, "We need one more test pass for QA.")
    retriever.add_final("u2", 2000, "Ship date stays on Friday.")
    retriever.drain()
    retriever.add_final("u2", 2000, "Ship date moved to Monday.")
    retriever.drain()
    context, snippets = retriever.retrieve(chunk, "", 999000)
    assert snippets == ()
    assert "Ship date moved to Monday." in context
    assert "Ship date stays on Friday." not in context


def test_queue_overflow_marks_resync_and_rebuilds_from_sqlite(tmp_path):
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "live", ["The export is blocked by the CSV path.", "We need one more test pass.",
                            "QA will confirm the fix on Friday."])
    fact_chunk = "The export is blocked by the CSV path. We need one more test pass. QA will confirm the fix on Friday."
    junk_chunk = ("Junk filler line for the overflow test. " * 2).strip() + " Junk filler line for the overflow test."
    vectors = {fact_chunk: unit(0), junk_chunk: with_cosine(unit(0), 0.2, 2)}
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "", encoder=FakeEncoder(vectors))
    for index in range(64):
        retriever.add_final(f"j{index}", index * 1000, "Junk filler line for the overflow test.")
    assert retriever.resync is False
    retriever.add_final("j64", 64000, "Junk filler line for the overflow test.")
    assert retriever.resync is True
    retriever.drain()
    context, snippets = retriever.retrieve(fact_chunk, "", 999000)
    assert snippets == () and "CSV path" in context


def test_stale_deleted_and_trimmed_hits_are_dropped(tmp_path):
    query = "The export is blocked by the CSV path. We need one more test pass. QA will confirm the fix on Friday."
    trim_query = "The trimmed capture holds this line. Another line for the trim. A third line completes it."
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "",
                                 encoder=FakeEncoder({query: unit(0), trim_query: unit(1)}))
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "old", ["The export is blocked by the CSV path.", "We need one more test pass.",
                           "QA will confirm the fix on Friday."], title="Export plan")
    retriever.sync()
    context, snippets = retriever.retrieve(query, "", 999000)
    assert len(snippets) == 1
    import sqlite3
    connection = sqlite3.connect(tmp_path / "assistant.db")
    connection.execute("UPDATE capture_lines SET text = ? WHERE capture_id = 'old' AND utterance_id = 'old-0'",
                       ("The revised line blocks the CSV export path.",))
    connection.commit()
    connection.close()
    context, snippets = retriever.retrieve(query, "", 999000)
    assert snippets == ()
    capture(store, "trim", ["The trimmed capture holds this line.", "Another line for the trim.",
                            "A third line completes it."])
    retriever.sync()
    context, snippets = retriever.retrieve(trim_query, "", 999000)
    assert len(snippets) == 1
    store.finish("trim", 4000)
    store.update("trim", {"trim_start": 1500, "trim_end": 999999})
    retriever.sync()
    context, snippets = retriever.retrieve("The trimmed capture holds this line. Another line for the trim. A third line completes it.", "", 999000)
    assert snippets == ()


def test_retrieval_ignores_background_inbox_database(tmp_path):
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "target", ["The target capture covers payroll.", "It replaces the old payroll.",
                              "Finance approves the payroll run."], title="Target", collection="Atlas")
    inbox = CaptureInbox(tmp_path / "captures.db")
    capture(inbox, "background", ["The background capture also covers payroll.", "It must never surface.",
                                  "This text stays out of retrieval."])
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "", encoder=FakeEncoder({}))
    retriever.sync()
    (tmp_path / "captures.db").unlink()
    context, snippets = retriever.retrieve("The target capture covers payroll. It replaces the old payroll. Finance approves the payroll run.",
                                           "", 999000)
    assert len(snippets) == 1 and snippets[0].capture.startswith("Atlas")


def test_persisted_vectors_are_reused_across_restarts(tmp_path):
    calls = []

    class CountingEncoder(FakeEncoder):
        def encode(self, texts):
            calls.extend(texts)
            return super().encode(texts)

    query = "The export is blocked by the CSV path. We need one more test pass. QA will confirm the fix on Friday."
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "old", ["The export is blocked by the CSV path.", "We need one more test pass.",
                           "QA will confirm the fix on Friday."])
    encoder = CountingEncoder({query: unit(0)})
    first = MeetingRetriever(tmp_path / "assistant.db", "live1", "", encoder=encoder)
    first.sync()
    assert calls
    calls.clear()
    second = MeetingRetriever(tmp_path / "assistant.db", "live2", "", encoder=encoder)
    second.sync()
    assert not calls
    context, snippets = second.retrieve(query, "", 999000)
    assert len(snippets) == 1


def test_missing_encoder_falls_back_to_keyword_search(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit", lambda kind, text="", **data: events.append((kind, text)))

    class BrokenEncoder:
        def encode(self, texts):
            raise OSError("model missing")

    query = "The export is blocked by the CSV path. We need one more test pass. QA will confirm the fix on Friday."
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "old", ["The export is blocked by the CSV path.", "We need one more test pass.",
                           "QA will confirm the fix on Friday."])
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "", encoder=BrokenEncoder())
    retriever.sync()
    context, snippets = retriever.retrieve(query, "", 999000)
    assert len(snippets) == 1
    assert [event for event in events if event == ("status", "Semantic search unavailable; using keyword search.")]


def test_retrieval_makes_no_network_calls(monkeypatch, tmp_path):
    import socket

    def deny(*args, **kwargs):
        raise AssertionError("network attempted")

    monkeypatch.setattr(socket.socket, "connect", deny)
    query = "The export is blocked by the CSV path. We need one more test pass. QA will confirm the fix on Friday."
    vectors = {query: unit(0)}
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "old", ["The export is blocked by the CSV path.", "We need one more test pass.",
                           "QA will confirm the fix on Friday."])
    vectors[query] = with_cosine(unit(0), 0.8, 4)
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "", encoder=FakeEncoder(vectors))
    retriever.sync()
    context, snippets = retriever.retrieve(query, "", 999000)
    assert len(snippets) == 1


def test_prepare_rag_reuses_verified_cache_and_fails_on_corruption(monkeypatch, tmp_path):
    import importlib.util
    import shutil
    import httpx

    spec = importlib.util.spec_from_file_location("prepare_rag", REPO_ROOT / "scripts" / "prepare-rag.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "BUNDLE", tmp_path / "rag")

    def blocked(request):
        raise httpx.ConnectError("network blocked", request=request)

    client = httpx.Client(transport=httpx.MockTransport(blocked), follow_redirects=True)
    (tmp_path / "rag").mkdir()
    shutil.copyfile(REPO_ROOT / "build" / "rag" / "model_quantized.onnx",
                    tmp_path / "rag" / "model_quantized.onnx")
    shutil.copyfile(REPO_ROOT / "build" / "rag" / "tokenizer.json",
                    tmp_path / "rag" / "tokenizer.json")
    assert module.stage(client=client)
    (tmp_path / "rag" / "model_quantized.onnx").write_bytes(b"corrupt")
    assert not module.stage(client=client)
REPO_ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
BUNDLE = REPO_ROOT / "build" / "rag"


@pytest.mark.skipif(not (BUNDLE / "model_quantized.onnx").exists(), reason="rag bundle not staged")
def test_staged_model_recovers_paraphrase_without_lexical_overlap(tmp_path):
    from dalistener.rag import Encoder

    encoder = Encoder(REPO_ROOT)
    vectors = encoder.encode(["The automobile needs repairs.", "The payroll forecast is ready."])
    assert vectors.shape == (1 + 1, 384)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-3)
    store = CaptureInbox(tmp_path / "assistant.db")
    capture(store, "garage", ["The automobile needs repairs.", "The mechanic will inspect it.",
                              "Parts arrive on Monday morning."], title="Garage")
    capture(store, "payroll", ["The quarterly payroll forecast is ready.", "Finance reviews the vendors.",
                               "HR approves the forecast today."], title="Payroll")
    retriever = MeetingRetriever(tmp_path / "assistant.db", "live", "", encoder=encoder)
    retriever.sync()
    context, snippets = retriever.retrieve("The car needs fixing.", "", 999000)
    assert len(snippets) == 1
    assert snippets[0].text.startswith("The automobile needs repairs.")