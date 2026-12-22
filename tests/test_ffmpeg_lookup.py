"""TTS fallback must find ffmpeg even when it is not on PATH (packaged exe)."""

import shutil
import sys
import types

from vat.pipeline import tts


def test_prefers_ffmpeg_on_path(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: r"C:\bin\ffmpeg.exe")
    assert tts.ffmpeg_path() == r"C:\bin\ffmpeg.exe"


def test_falls_back_to_imageio_bundle(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    mod = types.ModuleType("imageio_ffmpeg")
    mod.get_ffmpeg_exe = lambda: r"C:\bundle\ffmpeg.exe"
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", mod)
    assert tts.ffmpeg_path() == r"C:\bundle\ffmpeg.exe"


def test_returns_none_when_missing(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    assert tts.ffmpeg_path() is None


def test_missing_ffmpeg_gives_actionable_error(monkeypatch):
    import pytest

    monkeypatch.setattr(tts, "ffmpeg_path", lambda: None)

    mod = types.ModuleType("edge_tts")

    class Communicate:
        def __init__(self, *a, **k):
            pass

        async def stream(self):
            yield {"type": "audio", "data": b"mp3"}

    mod.Communicate = Communicate
    monkeypatch.setitem(sys.modules, "edge_tts", mod)

    from vat.providers.base import ProviderError

    with pytest.raises(ProviderError) as e:
        list(tts._edge_speak("xin chào", "vi-VN-HoaiMyNeural"))
    assert "ffmpeg" in str(e.value)
