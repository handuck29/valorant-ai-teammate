"""Mic that only supports 44.1 kHz must still open; capture rate must be used for resample."""

import sys
import types

import numpy as np

from vat.audio.capture import MicCapture
from vat.config import AudioConfig


class _Stream:
    def __init__(self, rate):
        self.rate = rate
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    def stop(self):
        pass

    def close(self):
        self.closed = True


def _fake_sd(attempts):
    mod = types.ModuleType("sounddevice")

    class InputStream:
        def __init__(self, *, samplerate, **kw):
            attempts.append(samplerate)
            if samplerate == 48000:
                raise RuntimeError("Invalid sample rate")
            self.samplerate = samplerate

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            pass

    mod.InputStream = InputStream
    return mod


def test_mic_opens_at_device_default_when_48k_unsupported(monkeypatch):
    attempts = []
    monkeypatch.setitem(sys.modules, "sounddevice", _fake_sd(attempts))
    sd = sys.modules["sounddevice"]
    sd.query_devices = lambda device, kind=None: {"default_samplerate": 44100.0}

    cap = MicCapture(AudioConfig(sample_rate=48000))
    cap.start()
    assert attempts == [48000, 44100]
    assert cap.capture_rate == 44100


def test_mic_capture_uses_actual_rate_for_resample(monkeypatch):
    """A 44.1k stream must be resampled from 44100, not from cfg 48000."""
    cap = MicCapture(AudioConfig(sample_rate=48000))
    cap.capture_rate = 44100
    cap.channels = 1
    tone = np.zeros(4410, dtype=np.float32)  # 0.1 s at 44.1k
    tone[:] = 0.5
    cap._on_frames(tone)
    out = cap.read(1600)  # 0.1 s at 16k
    assert out.shape == (1600,)
    assert abs(float(out[-1]) - 0.5) < 0.01
