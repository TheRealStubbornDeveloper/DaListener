from __future__ import annotations

import ctypes as c
import hashlib
import os
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PureWindowsPath

import numpy as np
import psutil


RATE = 48_000
FRAME_SAMPLES = RATE * 30 // 1_000


@dataclass(frozen=True, slots=True)
class AppSource:
    id: str
    name: str
    pid: int
    created: float
    active: bool


def process_loopback_available() -> bool:
    return sys.platform == "win32" and sys.getwindowsversion().build >= 20348


@contextmanager
def audio_apartment():
    ole = c.windll.ole32
    result = ole.CoInitializeEx(None, 0)
    if result < 0 and result & 0xFFFFFFFF != 0x80010106:  # already initialized as STA
        raise OSError(f"Could not initialize Windows audio (HRESULT 0x{result & 0xFFFFFFFF:08x})")
    try:
        yield
    finally:
        if result >= 0:
            ole.CoUninitialize()


def _app_source(pid: int, active: bool) -> AppSource:
    process = psutil.Process(pid)
    executable = process.exe()
    if not executable:
        raise psutil.AccessDenied(pid)
    name = PureWindowsPath(executable).stem
    labels = {
        "chrome": "Google Chrome", "msedge": "Microsoft Edge", "firefox": "Firefox",
        "ms-teams": "Microsoft Teams", "teams": "Microsoft Teams", "zoom": "Zoom",
        "spotify": "Spotify", "slack": "Slack", "discord": "Discord",
    }
    app_id = hashlib.sha256(os.path.normcase(executable).encode()).hexdigest()[:24]
    return AppSource(app_id, labels.get(name.lower(), name), pid, process.create_time(), active)


def _without_overlapping_trees(sources: list[AppSource]) -> list[AppSource]:
    by_pid = {source.pid: source for source in sources}
    excluded = set()
    for source in sources:
        try:
            parents = [by_pid[parent.pid] for parent in psutil.Process(source.pid).parents() if parent.pid in by_pid]
        except psutil.Error:
            excluded.add(source.pid)
            continue
        for parent in parents:
            if parent.id == source.id:
                excluded.add(source.pid)
            else:
                # Process loopback includes descendants. Never label another
                # known app's audio as its parent app's audio.
                excluded.add(parent.pid)
    return [source for source in sources if source.pid not in excluded]


def app_sources() -> tuple[list[AppSource], bool]:
    """Enumerate playback sessions across the active render endpoints."""
    from comtypes import CLSCTX_ALL, COMError
    from pycaw.api.audiopolicy import IAudioSessionControl2, IAudioSessionManager2
    from pycaw.pycaw import AudioUtilities

    sources = {}
    shared_pids = set()
    unattributed = False
    # IAudioSessionControl2's 15th vtable entry. A plain HRESULT return
    # preserves successful status codes that comtypes' out wrapper discards.
    get_process_id = c.WINFUNCTYPE(c.c_long, c.POINTER(c.wintypes.DWORD))(14, "GetProcessId")
    with audio_apartment():
        endpoints = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(0, 1)
        for index in range(endpoints.GetCount()):
            try:
                endpoint = endpoints.Item(index)
                manager = endpoint.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None)
                sessions = manager.QueryInterface(IAudioSessionManager2).GetSessionEnumerator()
                for slot in range(sessions.GetCount()):
                    session = sessions.GetSession(slot).QueryInterface(IAudioSessionControl2)
                    state = session.GetState()
                    if state == 2:  # expired
                        continue
                    process = c.wintypes.DWORD()
                    result = get_process_id(session, c.byref(process))
                    pid = process.value
                    if pid == os.getpid():
                        # WASAPI can expose a listening client as a session in
                        # our own process. It is never a playback target.
                        continue
                    if result != 0 or not pid:
                        if state == 1:
                            unattributed = True
                            if pid:
                                shared_pids.add(pid)
                        continue
                    if pid in sources and sources[pid].active:
                        continue
                    try:
                        sources[pid] = _app_source(pid, state == 1)
                    except (psutil.Error, OSError):
                        unattributed |= state == 1
            except COMError:
                unattributed = True
    candidates = [source for source in sources.values() if source.active and source.pid not in shared_pids]
    active = _without_overlapping_trees(candidates)
    return active + [
        source for source in sources.values() if not source.active and source.pid not in shared_pids
    ], unattributed or len(active) < len(candidates)


def device_reader(device_id: str, microphone: bool):
    """Stream a WASAPI device (microphone or output loopback) into frames."""

    def read(stop, emit, ready):
        from ..audio import AudioDeviceService

        with audio_apartment():
            devices = AudioDeviceService()
            device = (devices.resolve_microphone(device_id, False) if microphone
                      else devices.resolve_output_loopback(device_id, False))
            if not device:
                raise RuntimeError("The selected device is unavailable.")
            with device.recorder(samplerate=RATE) as recorder:
                ready()
                while not stop.is_set():
                    samples = recorder.record(numframes=FRAME_SAMPLES * 3).astype(np.float32)
                    emit(samples.mean(axis=1) if samples.ndim == 2 else samples)

    return read


def capture_process(source: AppSource, stop, emit, ready) -> None:
    """Capture one Windows process tree without opening the mixed endpoint."""
    from ctypes.wintypes import DWORD, LPCWSTR

    from comtypes import COMMETHOD, COMObject, GUID, IUnknown
    from pycaw.api.audioclient import IAudioClient
    from pycaw.api.audioclient.depend import WAVEFORMATEX

    class AgileObject(IUnknown):
        _iid_ = GUID("{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}")
        _methods_ = []

    class ActivateOperation(IUnknown):
        _iid_ = GUID("{72A22D78-CDE4-431D-B8CC-843A71199B6D}")
        _methods_ = [
            COMMETHOD([], c.HRESULT, "GetActivateResult",
                      (["out"], c.POINTER(c.HRESULT), "result"),
                      (["out"], c.POINTER(c.POINTER(IUnknown)), "interface")),
        ]

    class CompletionHandler(IUnknown):
        _iid_ = GUID("{41D949AB-9862-444A-80F6-C261334DA5EB}")
        _methods_ = [
            COMMETHOD([], c.HRESULT, "ActivateCompleted", (["in"], c.POINTER(ActivateOperation), "operation")),
        ]

    class CaptureClient(IUnknown):
        _iid_ = GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
        _methods_ = [
            COMMETHOD([], c.HRESULT, "GetBuffer", (["out"], c.POINTER(c.c_void_p), "data"),
                      (["out"], c.POINTER(DWORD), "frames"), (["out"], c.POINTER(DWORD), "flags"),
                      (["out"], c.POINTER(c.c_uint64), "devicePosition"),
                      (["out"], c.POINTER(c.c_uint64), "qpcPosition")),
            COMMETHOD([], c.HRESULT, "ReleaseBuffer", (["in"], DWORD, "frames")),
            COMMETHOD([], c.HRESULT, "GetNextPacketSize", (["out"], c.POINTER(DWORD), "frames")),
        ]

    class Blob(c.Structure):
        _fields_ = [("size", DWORD), ("data", c.c_void_p)]

    class ActivationVariant(c.Structure):
        # PROPVARIANT with VT_BLOB. The four WORD fields precede its union.
        _fields_ = [("type", c.c_ushort), ("reserved", c.c_ushort * 3), ("blob", Blob)]

    completion = threading.Event()

    class Handler(COMObject):
        _com_interfaces_ = [CompletionHandler, AgileObject]
        error = None
        client = None

        def ActivateCompleted(self, operation):
            try:
                result, interface = operation.GetActivateResult()
                if result or not interface:
                    raise OSError(f"Audio activation failed (HRESULT 0x{result & 0xFFFFFFFF:08x})")
                self.client = interface.QueryInterface(IAudioClient)
            except Exception as exc:
                self.error = exc
            finally:
                completion.set()

    def receive():
        kernel = c.WinDLL("kernel32", use_last_error=True)
        kernel.CreateEventW.argtypes = [c.c_void_p, c.c_int, c.c_int, LPCWSTR]
        kernel.CreateEventW.restype = c.c_void_p
        kernel.WaitForSingleObject.argtypes = [c.c_void_p, DWORD]
        kernel.WaitForSingleObject.restype = DWORD
        kernel.CloseHandle.argtypes = [c.c_void_p]
        activate = c.WinDLL("Mmdevapi").ActivateAudioInterfaceAsync
        activate.argtypes = [LPCWSTR, c.POINTER(GUID), c.POINTER(ActivationVariant),
                            c.POINTER(CompletionHandler), c.POINTER(c.POINTER(ActivateOperation))]
        activate.restype = c.HRESULT
        activate_params = (DWORD * 3)(1, source.pid, 0)  # process loopback, include the process tree
        variant = ActivationVariant(65, (c.c_ushort * 3)(), Blob(c.sizeof(activate_params), c.addressof(activate_params)))
        handler = Handler()
        operation = c.POINTER(ActivateOperation)()
        activate(r"VAD\Process_Loopback", c.byref(IAudioClient._iid_), c.byref(variant),
                 handler.QueryInterface(CompletionHandler), c.byref(operation))
        if not completion.wait(5):
            raise TimeoutError("Windows did not activate process audio")
        if handler.error:
            raise handler.error
        client = handler.client
        if stop.is_set() or _app_source(source.pid, source.active) != source:
            return
        channels = 2
        frame_bytes = channels * 2
        fmt = WAVEFORMATEX(1, channels, RATE, RATE * frame_bytes, frame_bytes, 16, 0)
        # Shared mode, loopback and event-driven delivery. The virtual endpoint
        # takes the requested format; GetMixFormat isn't implemented for it.
        client.Initialize(0, 0x20000 | 0x40000 | 0x80000000, 0, 0, c.byref(fmt), None)
        handle = kernel.CreateEventW(None, False, False, None)
        if not handle:
            raise c.WinError(c.get_last_error())
        try:
            client.SetEventHandle(handle)
            capture = client.GetService(c.byref(CaptureClient._iid_)).QueryInterface(CaptureClient)
            client.Start()
            try:
                ready()
                while not stop.is_set():
                    result = kernel.WaitForSingleObject(handle, 100)
                    if result == 0x102:
                        continue
                    if result != 0:
                        raise c.WinError(c.get_last_error())
                    while not stop.is_set() and capture.GetNextPacketSize():
                        data, frames, flags, _, _ = capture.GetBuffer()
                        try:
                            if flags & 0x2:  # AUDCLNT_BUFFERFLAGS_SILENT
                                samples = np.zeros(frames, dtype=np.float32)
                            else:
                                interleaved = np.frombuffer(c.string_at(data, frames * frame_bytes), dtype="<i2")
                                samples = interleaved.reshape(-1, channels).mean(axis=1, dtype=np.float32) / 32768
                        finally:
                            capture.ReleaseBuffer(frames)
                        emit(samples)
            finally:
                client.Stop()
        finally:
            kernel.CloseHandle(handle)

    with audio_apartment():
        receive()
