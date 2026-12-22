"""Watchdog spawn arguments: the helper must forward to the real detected cable."""

import os
import sys

import vat.__main__ as main_mod
from vat.config import load_config


class _FakePopen:
    captured: list[list[str]] = []

    def __init__(self, argv, *a, **kw):
        _FakePopen.captured.append(list(argv))

    def terminate(self):
        pass


def test_spawn_watchdog_uses_resolved_cable_and_mic(monkeypatch, tmp_path):
    import subprocess

    monkeypatch.setattr(subprocess, "Popen", _FakePopen)
    _FakePopen.captured = []

    cfg = load_config(tmp_path / "c.toml")
    cfg.audio.mic_device = "Microphone (Realtek)"
    cfg.audio.cable_device = ""  # default: auto-detected

    main_mod._spawn_watchdog(cfg, cable_device="CABLE Input (VB-Audio Virtual Cable)")

    assert len(_FakePopen.captured) == 1
    argv = _FakePopen.captured[0]
    assert argv[0] == sys.executable
    assert argv[1:3] == ["-m", "vat.audio.helper"]
    assert "--parent-pid" in argv and str(os.getpid()) in argv
    joined = " ".join(argv)
    assert "--cable" in argv and "CABLE Input" in joined
    assert "--mic" in argv and "Microphone (Realtek)" in joined


def test_spawn_watchdog_omits_unset_mic(monkeypatch, tmp_path):
    import subprocess

    monkeypatch.setattr(subprocess, "Popen", _FakePopen)
    _FakePopen.captured = []

    cfg = load_config(tmp_path / "c.toml")
    cfg.audio.mic_device = ""
    main_mod._spawn_watchdog(cfg, cable_device="CABLE Input")

    argv = _FakePopen.captured[0]
    assert "--mic" not in argv
    assert "CABLE Input" in " ".join(argv)


def test_spawn_watchdog_returns_none_on_failure(monkeypatch, tmp_path):
    import subprocess

    def boom(*a, **kw):
        raise OSError("no python")

    monkeypatch.setattr(subprocess, "Popen", boom)
    cfg = load_config(tmp_path / "c.toml")
    assert main_mod._spawn_watchdog(cfg, cable_device="CABLE Input") is None


def test_block_sizes_scale_with_cable_rate():
    """If the cable opens at 44.1 kHz the block must still be 20 ms."""
    for rate in (48000, 44100, 32000):
        block, stt_block, block_s = main_mod.block_sizes(rate)
        assert stt_block == 320
        assert abs(block_s - 0.02) < 0.0005, (rate, block_s)
        assert block == int(rate / 50)
