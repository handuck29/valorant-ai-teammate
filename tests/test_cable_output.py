"""CABLE Input: sample-rate fallback and never letting a write error kill the mic."""

import sys
import types

import numpy as np
import pytest

from vat.audio.mixer import CableOutput


def _fake_sd(attempts, fail_write=False, default_rate=44100.0, flaky_write=False):
    mod = types.ModuleType("sounddevice")

    class OutputStream:
        def __init__(self, *, samplerate, **kw):
            attempts.append(samplerate)
            if samplerate == 48000:
                raise RuntimeError("Invalid sample rate")
            self._writes = 0

        def start(self):
            pass

        def write(self, data):
            if fail_write:
                raise RuntimeError("device lost")
            self._writes += 1
            if flaky_write and self._writes == 1:
                raise RuntimeError("transient glitch")

        def stop(self):
            pass

        def close(self):
            pass

    mod.OutputStream = OutputStream
    mod.query_devices = lambda device, kind=None: {"default_samplerate": default_rate}
    return mod


def test_cable_opens_at_device_default_rate(monkeypatch):
    attempts = []
    monkeypatch.setitem(sys.modules, "sounddevice", _fake_sd(attempts))
    out = CableOutput("CABLE Input", sample_rate=48000)
    out.start()
    assert attempts == [48000, 44100]
    assert out.sample_rate == 44100


def test_write_error_does_not_raise(monkeypatch):
    """A lost cable must not kill the audio loop (that would also drop the mic)."""
    monkeypatch.setitem(sys.modules, "sounddevice", _fake_sd([], fail_write=True))
    out = CableOutput("CABLE Input", sample_rate=44100)
    out.start()
    out.write(np.zeros(480, dtype=np.float32))  # must not raise
    assert out.failed


def test_write_success_clears_failed_after_transient_error(monkeypatch):
    """A recovered stream must not stay 'failed' forever (report + auto-PTT)."""
    monkeypatch.setitem(sys.modules, "sounddevice", _fake_sd([], flaky_write=True))
    out = CableOutput("CABLE Input", sample_rate=44100)
    out.start()
    out.write(np.zeros(480, dtype=np.float32))
    assert out.failed and out.error
    out.write(np.zeros(480, dtype=np.float32))
    assert not out.failed and out.error == ""


def test_start_failure_raises_device_error(monkeypatch):
    def no_device(device, kind=None):
        raise RuntimeError("no such device")

    attempts = []
    mod = _fake_sd(attempts, default_rate=0.0)
    mod.query_devices = no_device
    monkeypatch.setitem(sys.modules, "sounddevice", mod)

    from vat.audio.devices import DeviceError

    with pytest.raises(DeviceError) as e:
        CableOutput("CABLE Input", sample_rate=48000).start()
    assert "CABLE" in str(e.value)
