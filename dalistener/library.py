"""Local transcript library: IDF-weighted term coverage over past finalized lines."""
from __future__ import annotations

import logging
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .dashboard.capture_inbox import CaptureInbox

MIN_SCORE = 0.90
CHUNK_LINES = 3
_WORD = re.compile(r"[a-z0-9']+")
CONTRACTIONS = frozenset({
    "what's", "why's", "how's", "where's", "when's", "who's", "it's", "that's", "there's",
    "we're", "you're", "they're", "i'm", "don't", "doesn't", "didn't", "can't", "won't",
    "isn't", "aren't", "wasn't", "weren't", "hasn't", "haven't", "hadn't", "wouldn't",
    "shouldn't", "couldn't", "we've", "you've", "they've", "i've", "we'll", "you'll",
    "they'll", "i'll", "let's",
})
STOP = frozenset({
    "the", "a", "an", "and", "or", "but", "if", "not", "is", "are", "was", "were", "be", "been",
    "am", "do", "does", "did", "can", "could", "would", "should", "will", "shall", "may", "might",
    "must", "have", "has", "had", "we", "you", "i", "they", "he", "she", "it", "to", "of", "in",
    "for", "on", "with", "this", "that", "these", "those", "at", "by", "from", "as", "about",
    "before", "after", "up", "down", "out", "so", "then", "there", "here", "what", "why", "how",
    "when", "where", "who", "which", "whom", "whose", "just", "like", "um", "uh", "yeah", "okay",
})

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Snippet:
    score: float
    capture: str
    started: float
    text: str


def _words(text):
    return [word for word in _WORD.findall(text.casefold().replace("’", "'"))
            if word not in STOP and word not in CONTRACTIONS]


def _seconds(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return 0.0


def chunk_lines(lines):
    """Group consecutive finalized lines into CHUNK_LINES-sized text chunks."""
    return [" ".join(lines[index:index + CHUNK_LINES]).strip()
            for index in range(0, len(lines), CHUNK_LINES)]


def build_idf(documents):
    """IDF weights plus the unseen-term weight over an iterable of term sets."""
    frequency = Counter()
    for terms in documents:
        frequency.update(terms)
    total = len(documents)
    return ({term: math.log((1 + total) / (1 + count)) + 1
             for term, count in frequency.items()}, math.log(1 + total) + 1)


def coverage(terms, chunk_terms, idf, unseen):
    """IDF-weighted term coverage of terms inside chunk_terms, in [0, 1]."""
    weight = sum(idf.get(term, unseen) for term in terms)
    if not weight:
        return 0.0
    return sum(idf.get(term, unseen) for term in terms if term in chunk_terms) / weight


class TranscriptLibrary:
    """Answers "did an earlier meeting already cover this?" with a score in [0, 1]."""

    def __init__(self, path: Path, exclude: str = ""):
        self.path = Path(path)
        self.exclude = exclude
        self._idf: dict[str, float] = {}
        self._unseen = 1.0
        self._chunks: list[tuple[str, float, str, set[str]]] | None = None

    def _load(self):
        chunks = []
        store = CaptureInbox(self.path)
        for kept in (False, True):
            offset = 0
            while True:
                page = store.list(kept, "", "", "", None, None, offset)
                for item in page["items"]:
                    if item["id"] == self.exclude:
                        continue
                    lines = [line["text"] for line in store.detail(item["id"])["lines"]
                             if line["final"]]
                    name = item.get("title") or item.get("source_name") or "Earlier meeting"
                    started = _seconds(item.get("started"))
                    for text in chunk_lines(lines):
                        terms = set(_words(text))
                        if len(terms) >= 4:
                            chunks.append((name, started, text, terms))
                if not page["more"]:
                    break
                offset += 60
        self._idf, self._unseen = build_idf([terms for _, _, _, terms in chunks])
        self._chunks = chunks

    def search(self, text, limit=3):
        if self._chunks is None:
            try:
                self._load()
            except Exception as exc:
                log.info("Transcript library unavailable: %s", exc)
                self._chunks, self._idf = [], {}
        terms = sorted(set(_words(text)))
        if not terms or not self._chunks:
            return []
        found = []
        for name, started, chunk_text, chunk_terms in self._chunks:
            score = coverage(terms, chunk_terms, self._idf, self._unseen)
            if score > 0:
                found.append(Snippet(round(score, 4), name, started, chunk_text))
        found.sort(key=lambda snippet: (-snippet.score, -snippet.started))
        return [snippet for snippet in found if snippet.score >= MIN_SCORE][:limit]
