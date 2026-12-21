import subprocess
import sys

import pytest

from vat import setup_check


def test_module_exposes_main():
    assert callable(setup_check.main)


def test_reports_ok_and_fail_lines(capsys):
    setup_check._line(True, "có cable")
    setup_check._line(False, "thiếu mic")
    out = capsys.readouterr().out
    assert "có cable" in out and "thiếu mic" in out
    assert setup_check.OK in out and setup_check.FAIL in out


def test_main_runs_offline_without_audio_or_key(tmp_path, monkeypatch):
    """--check must not crash on a machine with no audio devices and no API key."""
    monkeypatch.setattr(setup_check, "list_input_devices", lambda: [])
    monkeypatch.setattr(setup_check, "list_output_devices", lambda: [])
    monkeypatch.setattr(setup_check, "_record_loopback", lambda *a, **k: False)
    monkeypatch.setattr(setup_check, "_probe_api", lambda cfg: (False, "chưa có key"))
    code = setup_check.main(["--config", str(tmp_path / "none.toml")])
    assert code == 1  # missing everything -> non-zero, but no exception


def test_script_wrapper_is_runnable(tmp_path):
    from pathlib import Path

    script = Path(__file__).resolve().parent.parent / "scripts" / "setup_check.py"
    assert script.is_file()
    proc = subprocess.run(
        [sys.executable, str(script), "--help"], capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0
    assert "Kiểm tra" in proc.stdout


def test_record_loopback_downmixes_stereo_to_mono_wav(monkeypatch, tmp_path):
    """The cable is stereo; writing interleaved frames as mono gives a half-length, garbled WAV."""
    import sys
    import types
    import wave

    import numpy as np

    RATE = 48000
    SECONDS = 0.05
    LEFT, RIGHT = 0.5, 0.1

    class FakeStream:
        def __init__(self, frames: np.ndarray) -> None:
            self.flat = frames.ravel()
            self.pos = 0

        def read(self, n, exception_on_overflow=False):
            count = n * 2  # n frames * 2 channels, float32
            piece = self.flat[self.pos : self.pos + count]
            self.pos += count
            return piece.tobytes()

        def stop_stream(self):
            pass

        def close(self):
            pass

    class FakePA:
        def __init__(self):
            self.frames = np.tile(
                np.array([LEFT, RIGHT], dtype=np.float32), RATE  # 1 s stereo
            )

        def get_default_wasapi_loopback(self):
            return {"defaultSampleRate": RATE, "maxInputChannels": 2, "index": 0}

        def open(self, **kw):
            return FakeStream(self.frames)

        def terminate(self):
            pass

    fake = types.ModuleType("pyaudiowpatch")
    fake.PyAudio = FakePA
    fake.paFloat32 = 1
    monkeypatch.setitem(sys.modules, "pyaudiowpatch", fake)

    out = tmp_path / "loop.wav"
    assert setup_check._record_loopback(SECONDS, out) is True
    with wave.open(str(out), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == RATE
        nframes = wf.getnframes()
        pcm = np.frombuffer(wf.readframes(nframes), dtype=np.int16).astype(np.float32) / 32767.0

    # One second of 48k stereo read as mono would give ~0.5 s; must be the full 0.05 s.
    assert abs(nframes - int(RATE * SECONDS)) <= 2
    assert np.all(np.abs(pcm - (LEFT + RIGHT) / 2) < 0.01)


def test_setup_check_has_single_main_guard():
    from pathlib import Path
    src = (Path(setup_check.__file__)).read_text(encoding="utf-8")
    assert src.count('if __name__ == "__main__"') == 1
