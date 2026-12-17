from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from ..models import TranscriptEvent


EDITABLE_FIELDS = {
    "title", "kept", "pinned", "tags", "collection", "note", "summary", "trim_start", "trim_end", "generated",
    "source_name",
}


def timestamp(ms: int) -> str:
    minutes, seconds = divmod(ms // 1_000, 60)
    return f"{minutes:02d}:{seconds:02d}"


class CaptureInbox:
    """Durable, text-only review queue; independent of browser meeting history."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS captures (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    started REAL NOT NULL,
                    ended REAL,
                    title TEXT NOT NULL DEFAULT '',
                    kept INTEGER NOT NULL DEFAULT 0,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    tags TEXT NOT NULL DEFAULT '[]',
                    collection TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    generated TEXT,
                    trim_start INTEGER,
                    trim_end INTEGER
                );
                CREATE TABLE IF NOT EXISTS capture_lines (
                    capture_id TEXT NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
                    utterance_id TEXT NOT NULL,
                    start_ms INTEGER NOT NULL,
                    end_ms INTEGER NOT NULL,
                    revision INTEGER NOT NULL,
                    final INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    PRIMARY KEY (capture_id, utterance_id)
                );
                CREATE INDEX IF NOT EXISTS captures_review ON captures(kept, pinned, started);
                CREATE INDEX IF NOT EXISTS capture_line_time ON capture_lines(capture_id, start_ms);
            """)

    def recover(self) -> None:
        with self.connect() as db:
            db.execute("""
                UPDATE captures SET ended = started + COALESCE((
                    SELECT MAX(end_ms) / 1000.0 FROM capture_lines WHERE capture_id = captures.id
                ), 0) WHERE ended IS NULL
            """)
            db.execute("""
                DELETE FROM captures
                WHERE kept = 0 AND note = '' AND NOT EXISTS (
                    SELECT 1 FROM capture_lines WHERE capture_id = captures.id
                )
            """)

    @contextmanager
    def connect(self):
        with self.lock:
            db = sqlite3.connect(self.path)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("PRAGMA secure_delete=ON")
                with db:
                    yield db
            finally:
                db.close()

    def start(self, capture_id: str, source_id: str, source_name: str, started: float) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO captures (id, source_id, source_name, started) VALUES (?, ?, ?, ?)",
                (capture_id, source_id, source_name, started),
            )

    def save_overview(self, capture_id: str, summary: str, topics: list[dict], through_ms: int) -> None:
        generated = json.dumps({"topics": topics, "through_ms": through_ms}, ensure_ascii=False)
        with self.connect() as db:
            db.execute("UPDATE captures SET summary=?, generated=? WHERE id=? AND ended IS NULL",
                       (summary, generated, capture_id))

    def finish(self, capture_id: str, ended: float) -> None:
        with self.connect() as db:
            db.execute("UPDATE captures SET ended = MAX(started, ?) WHERE id = ? AND ended IS NULL", (ended, capture_id))
            db.execute("""
                DELETE FROM captures WHERE id = ? AND kept = 0 AND note = ''
                AND NOT EXISTS (SELECT 1 FROM capture_lines WHERE capture_id = captures.id)
            """, (capture_id,))

    def save_line(self, event: TranscriptEvent, utterance_id: str, offset_ms: int) -> bool:
        with self.connect() as db:
            result = db.execute("""
                INSERT INTO capture_lines
                (capture_id, utterance_id, start_ms, end_ms, revision, final, text)
                SELECT ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM captures WHERE id = ? AND ended IS NULL)
                ON CONFLICT(capture_id, utterance_id) DO UPDATE SET
                    start_ms=excluded.start_ms, end_ms=excluded.end_ms, text=excluded.text,
                    revision=excluded.revision, final=excluded.final
                WHERE capture_lines.final = 0 AND excluded.revision > capture_lines.revision
            """, (
                event.session_id, utterance_id, offset_ms + event.start_ms, offset_ms + event.end_ms,
                event.revision, event.stability == "final", event.text, event.session_id,
            ))
            return result.rowcount > 0

    def expire(self, retention_days: int) -> int:
        cutoff = time.time() - retention_days * 86_400
        with self.connect() as db:
            return db.execute("DELETE FROM captures WHERE kept = 0 AND ended < ?", (cutoff,)).rowcount

    @staticmethod
    def _public(row: sqlite3.Row) -> dict:
        item = dict(row)
        for key in ("started", "ended"):
            if item[key] is not None:
                item[key] = datetime.fromtimestamp(item[key], timezone.utc).isoformat()
        item["tags"] = json.loads(item["tags"])
        item["generated"] = json.loads(item["generated"]) if item["generated"] else None
        item["kept"] = bool(item["kept"])
        item["pinned"] = bool(item["pinned"])
        return item

    def pending_count(self) -> int:
        with self.connect() as db:
            return db.execute("SELECT COUNT(*) FROM captures WHERE kept = 0").fetchone()[0]

    def list(
        self, kept: bool, query: str, source: str, collection: str, since: float | None,
        before: float | None, offset: int,
    ) -> dict:
        with self.connect() as db:
            rows = db.execute("""
                SELECT c.*,
                    (SELECT text FROM capture_lines WHERE capture_id=c.id
                        AND (c.trim_start IS NULL OR end_ms > c.trim_start)
                        AND (c.trim_end IS NULL OR start_ms < c.trim_end) ORDER BY start_ms LIMIT 1) AS preview
                FROM captures c
                WHERE kept = :kept AND (:source = '' OR source_id = :source)
                    AND (:collection = '' OR collection = :collection)
                    AND (:since IS NULL OR started >= :since)
                    AND (:before IS NULL OR started < :before)
                    AND (:query = '' OR instr(lower(title || ' ' || source_name || ' ' || tags ||
                        ' ' || collection || ' ' || note || ' ' || summary ||
                        ' ' || coalesce(generated, '')), lower(:query)) > 0 OR EXISTS (
                            SELECT 1 FROM capture_lines WHERE capture_id = c.id
                                AND (c.trim_start IS NULL OR end_ms > c.trim_start)
                                AND (c.trim_end IS NULL OR start_ms < c.trim_end)
                                AND instr(lower(text), lower(:query)) > 0))
                ORDER BY pinned DESC, started DESC, id LIMIT 61 OFFSET :offset
            """, dict(kept=kept, query=query, source=source, collection=collection, since=since, before=before, offset=offset)).fetchall()
            sources = db.execute("""
                SELECT source_id AS id, MAX(source_name) AS name
                FROM captures WHERE kept = ? GROUP BY source_id ORDER BY name COLLATE NOCASE
            """, (kept,)).fetchall()
            collections = db.execute("""
                SELECT DISTINCT collection FROM captures WHERE kept = ? AND collection <> ''
                ORDER BY collection COLLATE NOCASE
            """, (kept,)).fetchall()
            items = [self._public(row) for row in rows[:60]]
            for item in items:
                del item["note"], item["summary"], item["generated"]
            return {
                "items": items, "more": len(rows) > 60,
                "sources": [dict(row) for row in sources],
                "collections": [row["collection"] for row in collections],
            }

    def detail(self, capture_id: str) -> dict:
        with self.connect() as db:
            row = self._require(db, capture_id)
            lines = db.execute("""
                SELECT utterance_id, start_ms, end_ms, final, text FROM capture_lines WHERE capture_id = ?
                AND (? IS NULL OR end_ms > ?) AND (? IS NULL OR start_ms < ?) ORDER BY start_ms, utterance_id
            """, (capture_id, row["trim_start"], row["trim_start"], row["trim_end"], row["trim_end"])).fetchall()
            return {**self._public(row), "lines": [dict(line) for line in lines]}

    @staticmethod
    def _require(db: sqlite3.Connection, capture_id: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM captures WHERE id = ?", (capture_id,)).fetchone()
        if row is None:
            raise KeyError(capture_id)
        return row

    def update(self, capture_id: str, changes: dict) -> dict:
        if changes.keys() - EDITABLE_FIELDS:
            raise ValueError("Unsupported capture field.")
        changes = changes.copy()
        with self.connect() as db:
            row = self._require(db, capture_id)
            if "trim_start" in changes or "trim_end" in changes:
                start = changes.get("trim_start", row["trim_start"])
                end = changes.get("trim_end", row["trim_end"])
                if (start is None) != (end is None) or (start is not None and end <= start):
                    raise ValueError("Set a start and end time, with the end after the start.")
                if row["ended"] is None:
                    raise ValueError("Wait until the capture finishes before trimming.")
                if start is not None and not db.execute("""
                    SELECT 1 FROM capture_lines WHERE capture_id = ? AND end_ms > ? AND start_ms < ? LIMIT 1
                """, (capture_id, start, end)).fetchone():
                    raise ValueError("The selected range must include a transcript line.")
                if (start, end) != (row["trim_start"], row["trim_end"]):
                    changes["generated"] = None
            if changes:
                if "tags" in changes:
                    changes["tags"] = json.dumps(changes["tags"], ensure_ascii=False)
                columns = ", ".join(f"{name} = ?" for name in changes)
                db.execute(f"UPDATE captures SET {columns} WHERE id = ?", (*changes.values(), capture_id))
        return self.detail(capture_id)

    def discard(self, capture_id: str) -> None:
        with self.connect() as db:
            row = self._require(db, capture_id)
            if row["ended"] is None:
                raise ValueError("Pause listening or wait until this capture finishes before discarding it.")
            db.execute("DELETE FROM captures WHERE id = ?", (capture_id,))

    def notes_input(self, capture_id: str) -> dict:
        item = self.detail(capture_id)
        if not item["kept"]:
            raise ValueError("Keep this capture before generating notes.")
        if item["ended"] is None:
            raise ValueError("Wait until the capture ends before generating notes.")
        if not item["lines"]:
            raise ValueError("There is no transcript to summarize.")
        return item

    def save_notes(self, capture_id: str, start: int | None, end: int | None, notes: dict) -> None:
        with self.connect() as db:
            row = self._require(db, capture_id)
            if not row["kept"] or (row["trim_start"], row["trim_end"]) != (start, end):
                raise ValueError("The capture changed while notes were generating. Generate notes again.")
            db.execute("UPDATE captures SET generated = ? WHERE id = ?", (json.dumps(notes, ensure_ascii=False), capture_id))

    def export(self, capture_id: str, markdown: bool) -> str:
        item = self.detail(capture_id)
        if not item["kept"]:
            raise ValueError("Keep this capture before exporting it.")
        title = item["title"] or item["source_name"]
        heading = "## " if markdown else ""
        output = [f"# {title}" if markdown else title, f'{item["source_name"]} · {item["started"]}', ""]
        summary = item["summary"] or (item["generated"] or {}).get("summary", "")
        if summary or item["note"]:
            output.extend([heading + "Notes", summary, item["note"], ""])
        for key in ("highlights", "decisions", "action_items"):
            excerpts = (item["generated"] or {}).get(key, [])
            if excerpts:
                output.append(heading + key.replace("_", " ").title())
                output.extend(f'- [{timestamp(line["start_ms"])}] {line["text"]}' for line in excerpts)
                output.append("")
        output.append(heading + "Transcript")
        output.extend(f'[{timestamp(line["start_ms"])}] {line["text"]}' for line in item["lines"])
        return "\n".join(output) + "\n"
