"""Replay a generated, mono PCM16 question through the local speech and configured LAN answer server."""
import asyncio
import contextlib
from pathlib import Path
import time
import wave
from unittest.mock import patch

import numpy as np

from dalistener import native_worker as worker
from dalistener.dashboard import windows_audio

root = Path(__file__).resolve().parents[1] / "build/native-check"
meeting = worker.Meeting(root, {"cmd": "start", "mode": "Server", "style": "Conversational"})
zoom = object()
events = []


def record(kind, text="", **kwargs):
    events.append((kind, text, time.monotonic()))
    if kind != "answer":
        print(kind, text, flush=True)


def playback(source, stop, emit, ready):
    assert source is zoom
    with wave.open(str(root / "question.wav"), "rb") as f:
        assert f.getnchannels() == 1 and f.getsampwidth() == 2
        rate = f.getframerate()
        data = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2") / 32768
    audio = np.interp(np.arange(round(len(data) * 48000 / rate)) * rate / 48000,
                      np.arange(len(data)), data).astype(np.float32)
    ready()
    for offset in range(0, len(audio), 1440):
        emit(audio[offset:offset+1440])
        stop.wait(.03)
    record("speech-end")
    for _ in range(600):
        emit(np.zeros(1440, np.float32))
        stop.wait(.03)
        if events[-1][0] == "answer" and time.monotonic() - events[-1][2] > .7:
            break
    meeting.stop.set()
    stop.wait(1)


with contextlib.ExitStack() as stack:
    stack.enter_context(patch.object(worker, "emit", record))
    stack.enter_context(patch.object(worker, "selected_zoom", lambda: zoom))
    stack.enter_context(patch.object(windows_audio, "capture_process", playback))
    meeting.prepare(stack)
    assert meeting.replies.chat is not None
    asyncio.run(asyncio.wait_for(meeting.capture(zoom), timeout=30))
    answer = [item for item in events if item[0] == "answer"]
    assert answer and answer[-1][1].strip() and any(item[0] == "question" for item in events)
    print("First suggestion after speech (s)", round(answer[0][2] - next(e[2] for e in events if e[0] == "speech-end"), 3))
    print(answer[-1][1])
