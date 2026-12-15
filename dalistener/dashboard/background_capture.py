from __future__ import annotations

import asyncio
import logging
import queue
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, ValidationError

from ..models import AudioFrame, SourceKind, TranscriptEvent, TranscriptionLanguage
from ..transcription import MoonshineEngine
from .capture_inbox import CaptureInbox
from .windows_audio import FRAME_SAMPLES, RATE, AppSource, app_sources, audio_apartment, capture_process, process_loopback_available


log = logging.getLogger(__name__)
SPEECH_GAP = 90
MAX_SOURCES = 4


class AppChoice(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{24}$")
    name: str = Field(min_length=1, max_length=120)


class ListeningSettings(BaseModel):
    enabled: bool = False
    mode: Literal["all", "apps", "output", "browser"] = "all"
    applications: list[AppChoice] = Field(default_factory=list, max_length=30)
    output_id: str | None = Field(default=None, max_length=400)
    microphone: bool = False
    retention_days: int = Field(default=7, ge=1, le=90)


class SoundSource:
    def __init__(self, identity: str, name: str, reader=None, browser: bool = False):
        self.identity = identity
        self.name = name
        self.browser = browser
        self.frames: queue.Queue[tuple[float, np.ndarray]] = queue.Queue(maxsize=70)
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.thread = None
        self.error = ""
        self.dropped = 0
        self.last_signal = 0.0
        self._pending = np.empty(0, dtype=np.float32)
        if reader:
            self.thread = threading.Thread(target=self._read, args=(reader,), daemon=True, name=f"audio-{name}")
            self.thread.start()
        else:
            self.ready.set()

    def _read(self, reader):
        try:
            reader(self.stop, self.accept, self.ready.set)
        except Exception as exc:
            self.error = str(exc)
            log.info("Audio source disconnected: %s: %s", self.name, exc)
        finally:
            self.stop.set()

    def accept(self, samples: np.ndarray, rate: int = RATE) -> None:
        if self.stop.is_set() or not samples.size:
            return
        if np.max(np.abs(samples)) >= .012:
            self.last_signal = time.monotonic()
        if rate != RATE:
            positions = np.arange(round(samples.size * RATE / rate)) * (rate / RATE)
            samples = np.interp(positions, np.arange(samples.size), samples).astype(np.float32)
        samples = np.concatenate((self._pending, samples))
        end = time.time()
        consumed = samples.size - samples.size % FRAME_SAMPLES
        for index in range(0, consumed, FRAME_SAMPLES):
            frame = (end - (samples.size - index) / RATE, samples[index:index + FRAME_SAMPLES])
            try:
                self.frames.put_nowait(frame)
            except queue.Full:
                self.dropped += 1
                try:
                    self.frames.get_nowait()
                except queue.Empty:
                    pass
                self.frames.put_nowait(frame)
        self._pending = samples[consumed:].copy()


def _device_reader(device_id: str, microphone: bool):
    def read(stop, emit, ready):
        from ..audio import AudioDeviceService

        with audio_apartment():
            devices = AudioDeviceService()
            device = devices.resolve_microphone(device_id, False) if microphone else devices.resolve_output_loopback(device_id, False)
            if not device:
                raise RuntimeError("The selected device is unavailable.")
            with device.recorder(samplerate=RATE) as recorder:
                ready()
                while not stop.is_set():
                    samples = recorder.record(numframes=FRAME_SAMPLES * 3).astype(np.float32)
                    emit(samples.mean(axis=1) if samples.ndim == 2 else samples)

    return read


class SpeechTrack:
    """Recognize speech bursts without sending idle audio to the speech model."""

    def __init__(self, source: SoundSource, inbox: CaptureInbox, model: MoonshineEngine, notify):
        import webrtcvad

        self.vad = webrtcvad.Vad(2)
        self.source = source
        self.inbox = inbox
        self.model = model
        self.notify = notify
        self.buffer: deque[tuple[float, np.ndarray]] = deque(maxlen=10)
        self.speech_frames = 0
        self.quiet_frames = 0
        self.capture_id: str | None = None
        self.started = 0.0
        self.last_voice = 0.0
        self.last_frame = 0.0
        self.engine: MoonshineEngine | None = None
        self.offset_ms = 0
        self.burst = ""
        self.sequence = 0

    def drain(self, limit: int = 14) -> None:
        for _ in range(limit):
            try:
                stamp, samples = self.source.frames.get_nowait()
            except queue.Empty:
                break
            self._frame(stamp, samples)
        if self.engine and time.time() - self.last_frame > 2 and self.source.frames.empty():
            self._end_burst()
        if self.capture_id and not self.engine and time.time() - self.last_voice >= SPEECH_GAP:
            self.finish()

    def _frame(self, stamp: float, samples: np.ndarray) -> None:
        if self.last_frame and stamp - self.last_frame > .4:
            self._end_burst()
            self.buffer.clear()
            self.speech_frames = 0
        if self.capture_id and stamp - self.last_voice >= SPEECH_GAP:
            self.finish()
        self.last_frame = stamp
        pcm = np.clip(samples * 32768, -32768, 32767).astype("<i2").tobytes()
        voiced = self.vad.is_speech(pcm, RATE)
        if self.engine:
            self._feed(stamp, samples)
            if voiced:
                self.last_voice = stamp
                self.quiet_frames = 0
            else:
                self.quiet_frames += 1
                if self.quiet_frames >= 30:
                    self._end_burst()
            return
        self.buffer.append((stamp, samples))
        self.speech_frames = self.speech_frames + 1 if voiced else 0
        if self.speech_frames < 3:
            return
        self.last_voice = stamp
        first_stamp = self.buffer[0][0]
        if not self.capture_id:
            self.capture_id = uuid.uuid4().hex
            self.started = first_stamp
            self.inbox.start(self.capture_id, self.source.identity, self.source.name, self.started)
        self.offset_ms = max(0, round((first_stamp - self.started) * 1_000))
        self.burst = uuid.uuid4().hex[:12]
        self.engine = MoonshineEngine(self.model.model_dir, "efficient", self._transcript, enable_finalizer=False)
        self.engine.transcriber = self.model.transcriber
        self.engine.start(self.capture_id, [SourceKind.SYSTEM], TranscriptionLanguage.ENGLISH)
        for buffered_stamp, buffered_samples in self.buffer:
            self._feed(buffered_stamp, buffered_samples)
        self.buffer.clear()

    def _feed(self, stamp: float, samples: np.ndarray) -> None:
        self.sequence += 1
        self.engine.accept(AudioFrame(SourceKind.SYSTEM, self.sequence, round(stamp * 1_000), RATE, 1, samples))

    def _transcript(self, event: TranscriptEvent) -> None:
        utterance_id = f"{self.burst}-{event.utterance_id}"
        if self.inbox.save_line(event, utterance_id, self.offset_ms):
            self.notify()

    def _end_burst(self) -> None:
        if self.engine:
            engine, self.engine = self.engine, None
            engine.close()
        self.speech_frames = 0
        self.quiet_frames = 0

    def finish(self) -> None:
        self._end_burst()
        self.buffer.clear()
        if self.capture_id:
            self.inbox.finish(self.capture_id, self.last_voice + .030)
            self.capture_id = None
            self.notify()


class BackgroundCapture:
    def __init__(self, data_dir: Path, publish):
        self.inbox = CaptureInbox(data_dir / "captures.db")
        self.settings_path = data_dir / "listening.json"
        self.model_path = data_dir / "Models" / "LocalFallback" / "Moonshine"
        self.publish = publish
        self.settings = self._load()
        self.state = {"message": "Listening is off.", "active": [], "transcribing": False, "audible": False}
        self.apps: dict[str, dict] = {app.id: app.model_dump() for app in self.settings.applications}
        self.outputs: list[dict] = []
        self.sources: dict[str, SoundSource] = {}
        self.tracks: dict[str, SpeechTrack] = {}
        self.retry_at: dict[str, float] = {}
        self.finish_requested: set[str] = set()
        self.revision = 0
        self.applied_revision = 0
        self.model: MoonshineEngine | None = None
        self.preparing: asyncio.Task | None = None
        self.task: asyncio.Task | None = None
        self.closing = False
        self.dirty = threading.Event()
        self.next_scan = 0.0
        self.next_expiry = 0.0
        self.discovery_message = ""
        self.prepare_error = ""

    def _load(self):
        try:
            return ListeningSettings.model_validate_json(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, ValidationError):
            return ListeningSettings()

    def configure(self, settings: ListeningSettings) -> dict:
        if settings.enabled and sys.platform != "win32":
            raise ValueError("Background listening is available on Windows.")
        if settings.mode == "apps" and not settings.applications:
            raise ValueError("Select at least one app.")
        if settings.enabled and settings.mode == "apps" and not process_loopback_available():
            raise ValueError("This Windows version cannot isolate individual apps.")
        temporary = self.settings_path.with_suffix(".tmp")
        temporary.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
        temporary.replace(self.settings_path)
        if settings.model_dump(exclude={"retention_days"}) != self.settings.model_dump(exclude={"retention_days"}):
            self.revision += 1
            for source in self.sources.values():
                source.stop.set()
            self._state("Updating sound sources…" if settings.enabled else "Listening is off.")
            self.prepare_error = ""
        self.settings = settings
        if settings.enabled and self.prepare_error:
            self.prepare_error = ""
        self.next_scan = 0
        self.next_expiry = 0
        return self.status()

    def status(self) -> dict:
        return {
            "supported": sys.platform == "win32",
            "can_target_apps": process_loopback_available(),
            "settings": self.settings.model_dump(),
            "sources": sorted(self.apps.values(), key=lambda app: app["name"].casefold()),
            "outputs": self.outputs,
            **self.state,
        }

    async def refresh_inventory(self) -> dict:
        if sys.platform == "win32":
            try:
                apps, _, outputs, _ = await asyncio.to_thread(self._inspect)
                self._update_inventory(apps, outputs)
            except Exception:
                log.exception("Could not inspect Windows audio devices")
        return self.status()

    @staticmethod
    def _inspect():
        # comtypes initializes its importing thread. Import it before asking
        # SoundCard to initialize a multithreaded apartment on that thread.
        apps, unknown = app_sources() if process_loopback_available() else ([], True)
        from ..audio import AudioDeviceService

        with audio_apartment():
            devices = AudioDeviceService()
            outputs = devices.list_outputs()
            try:
                microphone = next((device for device in devices.list_microphones() if device.is_default), None)
            except RuntimeError:
                microphone = None
        return apps, unknown, outputs, microphone

    def _update_inventory(self, apps, outputs):
        self.apps = {app.id: {**app.model_dump(), "active": False} for app in self.settings.applications}
        self.apps.update({app.id: {"id": app.id, "name": app.name, "active": app.active}
                         for app in sorted(apps, key=lambda app: app.active)})
        self.outputs = [{"id": device.id, "name": device.name, "default": device.is_default} for device in outputs]

    def _state(self, message, active=(), transcribing=False, audible=False):
        self.state = {"message": message, "active": list(active), "transcribing": transcribing, "audible": audible}

    def start(self) -> None:
        self.inbox.recover()
        self.task = asyncio.create_task(self._run())

    async def close(self) -> None:
        self.closing = True
        for source in self.sources.values():
            source.stop.set()
        if self.task:
            await self.task
        if self.preparing:
            prepared, = await asyncio.gather(self.preparing, return_exceptions=True)
            if isinstance(prepared, MoonshineEngine):
                prepared.close()
                prepared.transcriber.close()

    def open_browser(self, title: str) -> str:
        if not self.settings.enabled or self.settings.mode != "browser":
            raise ValueError("Enable Browser tab mode in Sound Sources before sharing a tab.")
        if not self.model:
            raise ValueError("The local speech model is still preparing. Try again when it is ready.")
        if sum(source.browser and not source.stop.is_set() for source in self.sources.values()) >= MAX_SOURCES - int(self.settings.microphone):
            raise ValueError("Stop another tab before adding a new browser source.")
        if self.applied_revision != self.revision:
            raise ValueError("Sound sources are updating. Try again in a moment.")
        source_id = uuid.uuid4().hex
        self.sources[source_id] = SoundSource(f"browser:{title.casefold()}", title, browser=True)
        return source_id

    def browser_audio(self, source_id: str, pcm: bytes, rate: int) -> bool:
        source = self.sources.get(source_id)
        if not source or source.stop.is_set() or not self.settings.enabled or self.settings.mode != "browser":
            return False
        if len(pcm) <= 65_536 and len(pcm) % 4 == 0:
            source.accept(np.frombuffer(pcm, dtype="<f4"), rate)
        return True

    def close_browser(self, source_id: str) -> None:
        if source := self.sources.get(source_id):
            source.stop.set()

    async def finish_capture(self, capture_id: str) -> dict:
        item = await asyncio.to_thread(self.inbox.detail, capture_id)
        if item["ended"] is None:
            self.finish_requested.add(capture_id)
        return {"ok": True}

    def _initialize_model(self) -> MoonshineEngine:
        model = MoonshineEngine(self.model_path, "efficient", lambda _event: None, enable_finalizer=False)
        model.prepare()
        return model

    async def _ready_model(self) -> bool:
        if self.model:
            return True
        if self.prepare_error:
            self._state(f"Local speech model unavailable: {self.prepare_error}")
            return False
        if self.preparing is None:
            self.preparing = asyncio.create_task(asyncio.to_thread(self._initialize_model))
        if not self.preparing.done():
            self._state("Preparing the small local English speech model…")
            return False
        try:
            self.model = self.preparing.result()
            return True
        except Exception as exc:
            self.prepare_error = str(exc)
            self._state(f"Local speech model unavailable: {exc}")
            return False
        finally:
            self.preparing = None

    async def _remove(self, key: str, *, drain=False) -> None:
        source = self.sources.pop(key)
        source.stop.set()
        if track := self.tracks.pop(key, None):
            if drain:
                await asyncio.to_thread(track.drain, source.frames.maxsize)
            await asyncio.to_thread(track.finish)
        if source.thread and source.thread.is_alive():
            await asyncio.to_thread(source.thread.join, .15)

    def _desired_sources(self, apps: list[AppSource], unknown: bool, outputs, microphone) -> dict:
        settings = self.settings
        desired = {}
        if settings.microphone and microphone:
            desired[f"microphone:{microphone.id}"] = ("microphone", microphone.name, _device_reader(microphone.id, True))
        if settings.mode == "output" or (settings.mode == "all" and not process_loopback_available()):
            if settings.mode == "output" and settings.output_id:
                target = next((device for device in outputs if device.id == settings.output_id), None)
            else:
                target = next((device for device in outputs if device.is_default), None)
            if target:
                desired[f"output:{target.id}"] = (f"output:{target.id}", f"System audio · {target.name}", _device_reader(target.id, False))
            self.discovery_message = ("Waiting for speech from the selected output."
                                      if target else "Selected output unavailable.")
            if settings.microphone and not microphone:
                self.discovery_message += " Default microphone unavailable."
            return desired
        if settings.mode == "browser":
            self.discovery_message = "Share a browser tab to start transcribing."
            return desired
        def app_key(app: AppSource) -> str:
            return f"app:{app.pid}:{app.created}"

        selected = {app.id for app in settings.applications}
        allowed = [app for app in apps if settings.mode == "all" or app.id in selected]
        candidates = [app for app in allowed if app.active or app_key(app) in self.sources]
        candidates.sort(key=lambda app: (not app.active, app_key(app) not in self.sources, app.pid))
        for app in candidates[:MAX_SOURCES - len(desired)]:
            def reader(stop, emit, ready, app=app):
                capture_process(app, stop, emit, ready)

            desired[app_key(app)] = (app.id, app.name, reader)
        active_count = sum(app.active for app in candidates)
        if active_count + int(settings.microphone and microphone is not None) > MAX_SOURCES:
            self.discovery_message = f"Listening to {MAX_SOURCES} sources; other active apps are waiting."
        elif settings.mode == "apps" and not active_count:
            self.discovery_message = ("Selected audio could not be isolated. Waiting for selected apps."
                                      if unknown else "Waiting for selected apps to play audio.")
        elif unknown and settings.mode == "all":
            self.discovery_message = "Some sources could not be identified. Select an output to capture mixed audio."
        else:
            self.discovery_message = "Waiting for speech."
        if settings.microphone and not microphone:
            self.discovery_message += " Default microphone unavailable."
        return desired

    async def _scan(self) -> None:
        self.next_scan = time.monotonic() + .75
        revision = self.revision
        try:
            apps, unknown, outputs, microphone = await asyncio.to_thread(self._inspect)
        except Exception as exc:
            log.info("Could not enumerate audio sources: %s", exc)
            self.discovery_message = "Sound sources are unavailable. Retrying…"
            return
        if revision != self.revision or self.closing:
            return
        self._update_inventory(apps, outputs)
        desired = self._desired_sources(apps, unknown, outputs, microphone)
        now = time.monotonic()
        for key in list(self.sources):
            source = self.sources[key]
            if source.stop.is_set() or (key not in desired and not source.browser):
                if source.error:
                    self.retry_at[key] = now + 3
                await self._remove(key, drain=not source.stop.is_set())
        self.retry_at = {key: until for key, until in self.retry_at.items() if until > now}
        if revision != self.revision or self.closing:
            return
        for key, (identity, name, reader) in desired.items():
            if key not in self.sources and key not in self.retry_at:
                self.sources[key] = SoundSource(identity, name, reader)

    async def _tick(self) -> None:
        if self.finish_requested:
            requests = self.finish_requested
            self.finish_requested = set()
            for track in self.tracks.values():
                if track.capture_id in requests:
                    await asyncio.to_thread(track.finish)
        if self.applied_revision != self.revision:
            revision = self.revision
            for key in list(self.sources):
                await self._remove(key)
            self.applied_revision = revision
            self.retry_at.clear()
            if revision != self.revision:
                return
        if time.monotonic() >= self.next_expiry:
            self.next_expiry = time.monotonic() + 60
            expired = await asyncio.to_thread(self.inbox.expire, self.settings.retention_days)
            if expired:
                self.dirty.set()
        if not self.settings.enabled:
            self._state("Listening is off.")
            return
        if not await self._ready_model():
            return
        if time.monotonic() >= self.next_scan:
            await self._scan()
        transcribing = False
        audible = False
        active = []
        for key, source in list(self.sources.items()):
            if self.applied_revision != self.revision or self.closing:
                return
            if source.stop.is_set():
                if source.browser:
                    await self._remove(key, drain=True)
                continue
            if not source.ready.is_set():
                continue
            if key not in self.tracks:
                self.tracks[key] = SpeechTrack(source, self.inbox, self.model, self.dirty.set)
            track = self.tracks[key]
            await asyncio.to_thread(track.drain)
            transcribing |= track.engine is not None
            audible |= time.monotonic() - source.last_signal < 1.25
            active.append(source.name)
        message = self.discovery_message
        if self.retry_at:
            message += " A source disconnected; retrying."
        if any(source.dropped for source in self.sources.values()):
            message += " Transcription fell behind; some audio was skipped."
        self._state(message, sorted(set(active)), transcribing, audible)

    async def _run(self) -> None:
        try:
            while not self.closing:
                try:
                    await self._tick()
                except Exception:
                    log.exception("Background capture failed")
                    for key in list(self.sources):
                        await self._remove(key)
                    self._state("Listening encountered an error. Retrying…")
                    await asyncio.sleep(1)
                if self.dirty.is_set():
                    self.dirty.clear()
                    self.publish("inbox.changed", None, {})
                await asyncio.sleep(.12 if self.settings.enabled else .6)
        finally:
            for key in list(self.sources):
                await self._remove(key)
            if self.model:
                self.model.close()
                self.model.transcriber.close()
