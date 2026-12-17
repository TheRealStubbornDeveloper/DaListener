"""Audio device resolution for capture.

`AudioDeviceService` resolves WASAPI devices through SoundCard. It is the
system-audio (output loopback) and microphone resolution path used by
`windows_audio.device_reader` and `background_capture`. Restored after the
legacy-app refactor removed it while these callers still imported it.
"""
from __future__ import annotations

import soundcard as sc

from .models import AudioDevice, SourceKind


class AudioDeviceService:
    def list_microphones(self) -> list[AudioDevice]:
        default = sc.default_microphone()
        default_id = str(default.id) if default else None
        devices = []
        for device in sc.all_microphones(include_loopback=False):
            devices.append(AudioDevice(
                id=str(device.id), name=device.name, kind=SourceKind.MICROPHONE,
                is_default=str(device.id) == default_id,
            ))
        return devices

    def list_outputs(self) -> list[AudioDevice]:
        default = sc.default_speaker()
        default_id = str(default.id) if default else None
        return [
            AudioDevice(
                id=str(device.id), name=device.name, kind=SourceKind.SYSTEM,
                is_default=str(device.id) == default_id,
            )
            for device in sc.all_speakers()
        ]

    def resolve_microphone(self, device_id: str | None, follow_default: bool):
        if follow_default or not device_id:
            return sc.default_microphone()
        return sc.get_microphone(device_id, include_loopback=False)

    def resolve_output_loopback(self, device_id: str | None, follow_default: bool):
        speaker = sc.default_speaker() if follow_default or not device_id else sc.get_speaker(device_id)
        if not speaker:
            raise RuntimeError("No output device is available")
        try:
            return sc.get_microphone(str(speaker.id), include_loopback=True)
        except Exception:
            loopbacks = [m for m in sc.all_microphones(include_loopback=True) if getattr(m, "isloopback", False)]
            match = next((m for m in loopbacks if speaker.name.lower() in m.name.lower()), None)
            if not match:
                raise RuntimeError(f"WASAPI loopback is unavailable for {speaker.name}")
            return match