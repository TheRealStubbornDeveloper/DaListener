"""Build a local, seekable review of a meeting using the native transcription pipeline."""
import argparse
from contextlib import ExitStack
import hashlib
import os
from urllib.parse import quote
import json
from pathlib import Path
import time
from unittest.mock import patch

import av
import numpy as np
import psutil

from dalistener import native_worker
from dalistener.answer_provider import connect
from dalistener.assistant import Chat
from dalistener.dashboard.intelligence import watched_name
from dalistener.models import AudioFrame, SourceKind, TranscriptionLanguage


def transcribe(path, root):
    started = time.perf_counter()
    lines, levels, drafts = [], [], {}
    cursor = 0
    proc = psutil.Process()
    peak = 0
    progress = []
    meeting = native_worker.Meeting(root, {"mode": "Transcript only", "cmd": "start"})
    rate = 48000

    def receive(kind, text="", **fields):
        if kind == "question":
            lines[-1]["question"] = text
        elif kind == "line":
            if fields["final"]:
                lines.append(dict(id=current.utterance_id, start=current.start_ms, end=current.end_ms,
                                  text=text, at=cursor // 48, drafts=drafts.pop(current.utterance_id, [])))
            else:
                drafts.setdefault(current.utterance_id, []).append([cursor // 48, text])

    class Review:
        def save_line(self, event, key, offset):
            nonlocal current
            current = event
            return True

    current = None
    meeting.store = Review()
    with ExitStack() as stack:
        stack.enter_context(patch.object(native_worker, "emit", receive))
        meeting.prepare(stack)
        engine = meeting.engine
        engine.start(meeting.id, [SourceKind.SYSTEM], TranscriptionLanguage.ENGLISH)
        media = stack.enter_context(av.open(str(path)))
        stream = media.streams.audio[0]
        resample = av.AudioResampler(format="flt", layout="mono", rate=rate, frame_size=1440)
        run = time.perf_counter()
        def frames():
            for frame in media.decode(stream):
                yield from resample.resample(frame)
            yield from resample.resample(None)
        for seq, frame in enumerate(frames()):
            samples = frame.to_ndarray().reshape(-1)
            cursor += len(samples)
            levels.append(round(float(np.sqrt(np.mean(samples ** 2))), 5))
            engine.accept(AudioFrame(SourceKind.SYSTEM, seq, cursor // 48, rate, 1, samples))
            if seq % 100 == 0:
                peak = max(peak, proc.memory_info().rss)
            if seq % 2000 == 0:
                progress.append([round(cursor / rate, 2), round(time.perf_counter() - run, 2), round(peak / 2**20, 1)])
                print("Audio seconds, elapsed seconds, peak MiB", progress[-1], flush=True)
        engine.stop()
        elapsed = time.perf_counter() - run
    return dict(duration=round(cursor/rate, 3), warmup=round(run-started, 2), elapsed=round(elapsed, 2),
                peakMiB=round(peak / 2**20, 1), lines=lines, levels=levels, file=path.name, progress=progress)


def render(video, out, data, title):
    if not data["lines"]:
        raise ValueError("No finalized speech was detected.")
    for line in data["lines"]:
        line["mention"] = watched_name(line["text"])
    try:
        url = quote(Path(os.path.relpath(video, out)).as_posix())
    except ValueError:
        url = video.as_uri()
    data.update(src=url, digest=hashlib.sha256((video.name + str(video.stat().st_size)).encode()).hexdigest(),
                size=video.stat().st_size, title=title)
    template = Path(__file__).with_name("replay.html").read_text(encoding="utf-8")
    # Treat every transcript line and remote answer as untrusted text.
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
    (out / "DaListener.html").write_text(template.replace("__REPLAY_DATA__", payload), encoding="utf-8")
    (out / "Transcript.txt").write_text("\n\n".join(
        f"{l['start']//60000:02}:{l['start']//1000%60:02}  {l['text']}" for l in data["lines"]), encoding="utf-8")


def suggest(data, cache, selected=None, questions_only=False):
    backend = connect({})
    chat = Chat(backend)
    for label, style in [("Suggested reply", "Conversational"), ("Shorter", "Shorter"), ("Clarify", "Clarify")]:
        for index, line in enumerate(data["lines"]):
            if not line.get("question") or label in line.get("answers", {}):
                continue
            if selected and line["start"] not in selected:
                continue
            context = "" if questions_only else "\n".join(l["text"] for l in data["lines"][max(0, index-3):index])[-1000:]
            start = time.perf_counter()
            pieces = chat.stream(line["question"], context, style)
            first = next(pieces)
            delay = time.perf_counter() - start
            reply = (first + "".join(pieces)).strip()
            if not reply:
                raise ValueError("Empty answer")
            line.setdefault("answers", {})[label] = reply
            line["model"] = backend.model
            line.setdefault("delays", {})[label] = round(delay, 2)
            print(index, label, round(delay, 2), flush=True)
            cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("video", type=Path)
    cli.add_argument("--root", type=Path, default=Path("build/native-check"))
    cli.add_argument("--output", type=Path, default=Path("build/replay"))
    cli.add_argument("--title", default="Zoom meeting replay")
    cli.add_argument("--reuse", action="store_true", help="Read a previous run.json for this recording")
    cli.add_argument("--answers", action="store_true",
                     help="Send detected questions and recent text to the configured LAN server")
    cli.add_argument("--answer-at", type=int, nargs="+", help="Limit requests to these exact start times in ms")
    cli.add_argument("--questions-only", action="store_true", help="Omit all preceding context")
    cli.add_argument("--examples", type=Path, help="JSON with clearly labeled example replies by line start (ms)")
    args = cli.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    cache = args.output / "run.json"
    if args.reuse:
        data = json.loads(cache.read_text(encoding="utf-8"))
        if data["file"] != args.video.name:
            raise ValueError("Cached transcript belongs to a different recording.")
    else:
        data = transcribe(args.video.resolve(), args.root.resolve())
        cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if args.examples:
        if args.answers:
            cli.error("Choose written examples or generated replies, not both")
        examples = json.loads(args.examples.read_text(encoding="utf-8"))
        for line in data["lines"]:
            if line.get("question") and str(line["start"]) in examples:
                line["answers"] = examples[str(line["start"])]
                line["example"] = True
    render(args.video.resolve(), args.output.resolve(), data, args.title)
    if args.answers:
        suggest(data, cache, args.answer_at, args.questions_only)
        render(args.video.resolve(), args.output.resolve(), data, args.title)
    print("Duration", data["duration"], "elapsed", data["elapsed"], "lines", len(data["lines"]))
