"""Offline meeting retrieval: MiniLM embeddings over a local LanceDB index.

Vectors live only in the content-addressed ``minilm_v1`` table next to the
meeting database. The lexical IDF fallback keeps answers working when the
embedding bundle is missing, and retrieval never touches the network.
"""
from __future__ import annotations

import contextlib
import hashlib
import logging
import queue
import re
import threading
from collections import defaultdict
from pathlib import Path

import numpy as np

from .dashboard.capture_inbox import CaptureInbox, timestamp
from .library import CHUNK_LINES, MIN_SCORE, Snippet, _seconds, _words, build_idf, coverage

log = logging.getLogger(__name__)

VECTOR_DIM = 384
SEMANTIC_GATE = 0.60
BATCH = 8
MAX_TOKENS = 256


def chunk_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _norm(text: str) -> str:
    return re.sub(r"\W+", "", text.casefold())


class Encoder:
    """Lazy offline MiniLM encoder over the staged bundle (no downloads)."""

    def __init__(self, root):
        self.root = Path(root)
        self._session = None
        self._tokenizer = None
        self._lock = threading.Lock()

    @staticmethod
    def bundle_dir():
        import sys
        if getattr(sys, "frozen", False):
            return Path(sys._MEIPASS) / "rag"
        return Path(__file__).resolve().parent.parent / "build" / "rag"

    def load(self):
        if self._session is not None:
            return self._session
        with self._lock:
            if self._session is None:
                import onnxruntime as ort
                from tokenizers import Tokenizer
                bundle = self.bundle_dir()
                options = ort.SessionOptions()
                options.intra_op_num_threads = 1
                options.inter_op_num_threads = 1
                self._session = ort.InferenceSession(
                    str(bundle / "model_quantized.onnx"),
                    providers=["CPUExecutionProvider"], sess_options=options)
                self._tokenizer = Tokenizer.from_file(str(bundle / "tokenizer.json"))
                self._tokenizer.no_padding()
                self._tokenizer.enable_truncation(max_length=MAX_TOKENS - 2)
            return self._session

    @staticmethod
    def _token_ids(tokenizer, text):
        ids = tokenizer.encode(text).ids
        if not ids or ids[0] != 101:
            ids = [101, *ids]
        if ids[-1] != 102:
            ids = [*ids, 102]
        return ids

    def encode(self, texts):
        session = self.load()
        inputs = [(item.name, item.type) for item in session.get_inputs()]
        vectors = []
        for start in range(0, len(texts), BATCH):
            batch = [self._token_ids(self._tokenizer, text) for text in texts[start:start + BATCH]]
            width = max(len(ids) for ids in batch)
            rows, masks = [], []
            for ids in batch:
                rows.append(ids + [0] * (width - len(ids)))
                masks.append([1] * len(ids) + [0] * (width - len(ids)))
            feeds = {}
            for name, kind in inputs:
                if "mask" in name.casefold():
                    values = masks
                elif "token_type" in name.casefold():
                    values = [[0] * width for _ in rows]
                else:
                    values = rows
                feeds[name] = np.array(values, dtype=np.int64 if "int64" in kind else np.int32)
            hidden = session.run(None, feeds)[0]
            mask = np.array(masks, dtype=np.float32)[..., None]
            pooled = (hidden * mask).sum(axis=1) / np.maximum(mask.sum(axis=1), 1e-9)
            vectors.append(pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12))
        if not vectors:
            return np.zeros((0, VECTOR_DIM), dtype=np.float32)
        return np.concatenate(vectors).astype(np.float32)


class MeetingRetriever:
    """Content-addressed retrieval over the meeting's SQLite transcript.

    Publishes records as each history batch completes, keeps one 64-slot queue
    for live finals, and resolves every shortlisted prior hit against current
    SQLite text, project and trim before use.
    """

    def __init__(self, path, active_id: str, project: str = "", encoder=None):
        self.path = Path(path)
        self.active_id = active_id
        self.project = " ".join(str(project or "").split())
        self.store = CaptureInbox(self.path)
        self.encoder = encoder if encoder is not None else Encoder(self.path.parent)
        self.pending = queue.Queue(64)
        self.resync = False
        self.ready = threading.Event()
        self.lines: list[tuple[int, str]] = []
        self.seen: dict[str, int] = {}
        self.records: dict[str, dict] = {}
        self.capture_keys = defaultdict(set)
        self._table = None
        self._existing = None
        self._syncing = True
        self._offset = 0
        self._kept = False
        self._lexical = None
        self._degraded = False
        self._lock = threading.Lock()

    # -- ingestion ---------------------------------------------------------

    def add_final(self, utterance_id: str, start_ms: int, text: str):
        try:
            self.pending.put_nowait((utterance_id, start_ms, text))
        except queue.Full:
            self.resync = True

    def drain(self):
        while True:
            try:
                item = self.pending.get_nowait()
            except queue.Empty:
                return
            self._apply(item)

    def _apply(self, item):
        utterance_id, start_ms, text = item
        if self.resync:
            self.resync = False
            self.lines = [(line["start_ms"], line["text"])
                          for line in self.store.detail(self.active_id)["lines"]
                          if line["final"]]
            self.seen = {}
        if utterance_id in self.seen:
            self.lines[self.seen[utterance_id]] = (start_ms, text)
        else:
            self.seen[utterance_id] = len(self.lines)
            self.lines.append((start_ms, text))
        self._refresh_active()

    def _refresh_active(self):
        chunks = self._chunks(self.lines)
        keys = {chunk_key(text) for text, _ in chunks}
        old = self.capture_keys[self.active_id]
        removed = old - keys
        added = [(text, group) for text, group in chunks if chunk_key(text) not in old]
        if removed:
            table = self._open()
            if table is not None:
                for key in removed:
                    with contextlib.suppress(Exception):
                        table.delete(f"key = '{key}'")
            with self._lock:
                self.capture_keys[self.active_id] = keys
                for key in removed:
                    self.records.pop(key, None)
                self._lexical = None
        if added:
            if self._store_vectors([text for text, _ in added]):
                with self._lock:
                    self.capture_keys[self.active_id] = keys
                    for text, group in added:
                        self.records[chunk_key(text)] = {
                            "capture_id": self.active_id, "project": self.project, "title": "",
                            "started": 0.0, "start_ms": group[0][0], "text": text, "lines": group}
                    self._lexical = None

    def run(self, stop):
        while not stop.is_set():
            self.drain()
            if self._syncing:
                if not self._sync_step():
                    self._syncing = False
                    self.ready.set()
                    self._prune_orphans()
                continue
            try:
                item = self.pending.get(timeout=.25)
            except queue.Empty:
                continue
            self._apply(item)

    def sync(self):
        self._kept = False
        self._offset = 0
        while self._sync_step():
            pass
        self._syncing = False
        self.ready.set()
        self._prune_orphans()

    def _sync_step(self):
        self._syncing = True
        try:
            page = self.store.list(self._kept, "", "", "", None, None, self._offset)
        except Exception:
            return False
        for item in page["items"]:
            if item["id"] != self.active_id:
                self._index_capture(item)
        if page["more"]:
            self._offset += 60
            return True
        if not self._kept:
            self._kept = True
            self._offset = 0
            return True
        return False

    def _index_capture(self, item):
        try:
            detail = self.store.detail(item["id"])
        except Exception:
            return
        rows = [(line["start_ms"], line["text"]) for line in detail["lines"] if line["final"]]
        chunks = self._chunks(rows)
        existing = self._existing_keys()
        missing = [text for text, _ in chunks if chunk_key(text) not in existing]
        if missing and self._store_vectors(missing):
            existing.update(chunk_key(text) for text in missing)
        title = detail.get("title") or detail.get("source_name") or ""
        started = _seconds(detail.get("started"))
        with self._lock:
            self.capture_keys[item["id"]] |= {chunk_key(text) for text, _ in chunks}
            for text, group in chunks:
                self.records[chunk_key(text)] = {
                    "capture_id": item["id"], "project": detail.get("collection") or "",
                    "title": title, "started": started, "start_ms": group[0][0],
                    "text": text, "lines": group}
            self._lexical = None

    @staticmethod
    def _chunks(rows):
        chunks = []
        for index in range(0, len(rows), CHUNK_LINES):
            group = rows[index:index + CHUNK_LINES]
            text = " ".join(text for _, text in group).strip()
            if len(set(_words(text))) >= 4:
                chunks.append((text, group))
        return chunks

    def _open(self):
        if self._table is not None:
            return self._table
        try:
            import lancedb
            import pyarrow as pa
            db = lancedb.connect(str(self.path.parent / "meeting-rag"))
            if "minilm_v1" in list(db.list_tables()):
                self._table = db.open_table("minilm_v1")
            else:
                self._table = db.create_table("minilm_v1", schema=pa.schema([
                    pa.field("key", pa.string()),
                    pa.field("vector", pa.list_(pa.float32(), VECTOR_DIM)),
                ]))
            return self._table
        except Exception as exc:
            log.info("Vector store unavailable: %s", exc)
            return None

    def _existing_keys(self):
        if self._existing is None:
            self._existing = set()
            table = self._open()
            if table is not None:
                with contextlib.suppress(Exception):
                    self._existing = set(table.to_arrow()["key"].to_pylist())
        return self._existing

    def _store_vectors(self, texts):
        if not texts:
            return True
        table = self._open()
        if table is None:
            return False
        try:
            vectors = self.encoder.encode(texts)
            table.add([{"key": chunk_key(text), "vector": vector.tolist()}
                       for text, vector in zip(texts, vectors)])
            return True
        except Exception as exc:
            log.info("Semantic embedding unavailable: %s", exc)
            self._degrade()
            return False

    def _prune_orphans(self):
        table = self._open()
        if table is None:
            return
        try:
            stale = set(table.to_arrow()["key"].to_pylist()) - set(self.records)
        except Exception:
            return
        for key in stale:
            with contextlib.suppress(Exception):
                table.delete(f"key = '{key}'")

    def _degrade(self):
        if not self._degraded:
            self._degraded = True
            from .native_worker import emit
            emit("status", "Semantic search unavailable; using keyword search.")

    # -- retrieval ---------------------------------------------------------

    def retrieve(self, query: str, context: str, start_ms: int, limit: int = 3):
        if not query.strip():
            return context, ()
        hits = self._lexical_hits(query) + self._semantic_hits(query)
        verified = []
        cache = {}
        for score, record in hits:
            if record["capture_id"] != self.active_id:
                if record["capture_id"] not in cache:
                    cache[record["capture_id"]] = self._current_chunks(record["capture_id"])
                if record["text"] not in cache[record["capture_id"]]:
                    continue
            verified.append((score, record))
        verified.sort(key=lambda hit: (-hit[0], -hit[1]["started"], -hit[1]["start_ms"]))
        prior = [hit for hit in verified if hit[1]["capture_id"] != self.active_id]
        if self.project:
            preferred = [hit for hit in prior if hit[1]["project"] == self.project]
            if not preferred:
                preferred = [hit for hit in prior if hit[1]["project"] != self.project]
        else:
            preferred = prior
        selected = []
        seen = set()
        for score, record in [hit for hit in verified if hit[1]["capture_id"] == self.active_id] \
                + preferred:
            norm = _norm(record["text"])
            if norm in seen:
                continue
            seen.add(norm)
            selected.append((score, record))
            if len(selected) >= limit:
                break
        m_lines = []
        snippets = []
        for score, record in selected:
            if record["capture_id"] == self.active_id:
                for line_ms, text in sorted(record["lines"]):
                    if line_ms < start_ms and _norm(text) not in _provided(context):
                        m_lines.append((line_ms, f"{timestamp(line_ms)}  {text}"))
            else:
                snippets.append(Snippet(round(score, 4), _snippet_label(record), record["started"],
                                        record["text"][:600]))
        if m_lines:
            m_lines.sort()
            tail = context[-2200:]
            context = ("\n".join([text for _, text in m_lines] + ([tail] if tail else [])))[-4000:]
        return context, tuple(snippets)

    def _lexical_hits(self, query):
        terms = sorted(set(_words(query)))
        if not terms:
            return []
        with self._lock:
            records = list(self.records.values())
        idf, unseen = build_idf([set(_words(record["text"])) for record in records])
        found = []
        for record in records:
            score = coverage(terms, set(_words(record["text"])), idf, unseen)
            if score >= MIN_SCORE:
                found.append((score, record))
        return found

    def _semantic_hits(self, query):
        try:
            table = self._open()
            if table is None:
                return []
            vector = self.encoder.encode([query])[0]
            found = []
            for row in table.search(vector).distance_type("cosine").limit(12).to_list():
                similarity = 1.0 - float(row["_distance"])
                if similarity >= SEMANTIC_GATE:
                    record = self.records.get(row["key"])
                    if record is not None:
                        found.append((similarity, record))
            return found
        except Exception as exc:
            log.info("Semantic retrieval unavailable: %s", exc)
            self._degrade()
            return []

    def _current_chunks(self, capture_id):
        try:
            detail = self.store.detail(capture_id)
        except Exception:
            return set()
        rows = [(line["start_ms"], line["text"]) for line in detail["lines"] if line["final"]]
        return {text for text, _ in self._chunks(rows)}


def _provided(context):
    lines = set()
    for line in context.splitlines():
        _, _, text = line.partition("  ")
        if text.strip():
            lines.add(_norm(text))
    return lines


def _snippet_label(record):
    parts = [record["project"] or "Unassigned"]
    if record["title"]:
        parts.append(record["title"])
    parts.append(timestamp(record["start_ms"]))
    return " · ".join(parts)