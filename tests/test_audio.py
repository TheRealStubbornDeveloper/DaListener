"""System-audio (WASAPI loopback) resolution.

Regression: `dalistener.audio` was deleted in the legacy-app refactor while
`windows_audio.device_reader` and `background_capture` still import
`AudioDeviceService` from it, so system-audio capture died with
ModuleNotFoundError. These tests pin the loopback resolution contract.
"""
import pytest


class _Speaker:
    id = "spk-1"
    name = "Speakers"


class _Loopback:
    id = "lb-1"
    name = "Loopback for Speakers"
    isloopback = True


def test_resolve_output_loopback_returns_speaker_loopback(monkeypatch):
    from dalistener import audio

    monkeypatch.setattr(audio.sc, "default_speaker", lambda: _Speaker())
    monkeypatch.setattr(audio.sc, "get_microphone",
                        lambda device_id, include_loopback=False: _Loopback())
    device = audio.AudioDeviceService().resolve_output_loopback("", False)
    assert device.id == "lb-1"


def test_resolve_output_loopback_raises_when_no_speaker(monkeypatch):
    from dalistener import audio

    monkeypatch.setattr(audio.sc, "default_speaker", lambda: None)
    with pytest.raises(RuntimeError):
        audio.AudioDeviceService().resolve_output_loopback("", False)


def test_resolve_output_loopback_falls_back_to_named_loopback(monkeypatch):
    from dalistener import audio

    def boom(device_id, include_loopback=False):
        raise OSError("no direct loopback")

    monkeypatch.setattr(audio.sc, "default_speaker", lambda: _Speaker())
    monkeypatch.setattr(audio.sc, "get_microphone", boom)
    monkeypatch.setattr(audio.sc, "all_microphones", lambda include_loopback=False: [_Loopback()])
    device = audio.AudioDeviceService().resolve_output_loopback("", False)
    assert device.id == "lb-1"


def test_resolve_output_loopback_raises_when_loopback_unavailable(monkeypatch):
    from dalistener import audio

    def boom(device_id, include_loopback=False):
        raise OSError("no direct loopback")

    monkeypatch.setattr(audio.sc, "default_speaker", lambda: _Speaker())
    monkeypatch.setattr(audio.sc, "get_microphone", boom)
    monkeypatch.setattr(audio.sc, "all_microphones", lambda include_loopback=False: [])
    with pytest.raises(RuntimeError):
        audio.AudioDeviceService().resolve_output_loopback("", False)