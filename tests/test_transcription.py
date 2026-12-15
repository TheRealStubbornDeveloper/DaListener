import ctypes
import time
from types import SimpleNamespace

import numpy as np

from dalistener.models import TranscriptionLanguage
from dalistener.transcription import WhisperFinalizer, _fast_parser


class FakeWhisperModel:
    def __init__(self):
        self.transcribed_language = None

    def detect_language(self, **_kwargs):
        return "es", 0.4, [("tl", 0.72), ("en", 0.21), ("es", 0.07)]

    def transcribe(self, _audio, language, **_kwargs):
        self.transcribed_language = language
        return iter([SimpleNamespace(text=" Kumusta, mundo. ")]), SimpleNamespace(language=language)


def test_automatic_language_is_constrained_to_english_or_tagalog():
    finalizer = WhisperFinalizer.__new__(WhisperFinalizer)
    finalizer.model = FakeWhisperModel()

    result = finalizer.finalize(np.zeros(16_000, dtype=np.float32), TranscriptionLanguage.AUTO)

    assert finalizer.model.transcribed_language == "tl"
    assert result.text == "Kumusta, mundo."
    assert result.language == "tl"
    assert result.probability == 0.72


def test_explicit_english_skips_automatic_detection():
    finalizer = WhisperFinalizer.__new__(WhisperFinalizer)
    finalizer.model = FakeWhisperModel()

    result = finalizer.finalize(np.zeros(16_000, dtype=np.float32), TranscriptionLanguage.ENGLISH)

    assert finalizer.model.transcribed_language == "en"
    assert result.language == "en"
    assert result.probability == 1.0


def _transcript(lines_count=800):
    from moonshine_voice.moonshine_api import TranscriptC, TranscriptLineC
    keep = []
    lines = (TranscriptLineC * lines_count)()
    for index in range(lines_count):
        text = ctypes.create_string_buffer(f"line {index}".encode())
        audio = (ctypes.c_float * 16_000)()
        keep += [text, audio]
        line = lines[index]
        line.text = ctypes.cast(text, ctypes.POINTER(ctypes.c_char))
        line.audio_data = ctypes.cast(audio, ctypes.POINTER(ctypes.c_float))
        line.audio_data_count = 16_000
        line.id = index
        line.is_complete = 1
        line.is_updated = 1 if index >= lines_count - 2 else 0
        line.is_new = 0
    transcript = TranscriptC(lines=lines, line_count=lines_count)
    return ctypes.pointer(transcript), keep


def test_fast_parser_skips_unchanged_lines_and_audio():
    handle, keep = _transcript()
    parse = _fast_parser(False)
    start = time.perf_counter()
    transcript = parse(handle)
    elapsed = time.perf_counter() - start
    assert [line.line_id for line in transcript.lines] == [798, 799]
    assert [line.text for line in transcript.lines] == ["line 798", "line 799"]
    assert all(line.audio_data is None for line in transcript.lines)
    assert elapsed < 0.05

    transcript = _fast_parser(True)(handle)
    assert [line.line_id for line in transcript.lines] == [798, 799]
    assert all(isinstance(line.audio_data, np.ndarray) for line in transcript.lines)
    assert all(line.audio_data.dtype == np.float32 and line.audio_data.size == 16_000
               for line in transcript.lines)
