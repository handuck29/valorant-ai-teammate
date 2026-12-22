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


def test_probe_screen_reports_optional_modules_and_disabled_state(capsys):
    from vat.config import AppConfig

    setup_check._probe_screen(AppConfig())
    out = capsys.readouterr().out
    assert "Xem màn hình" in out
    assert "đang tắt" in out and "Riot/Vanguard" in out
    assert "Pillow" in out and "mss" in out and "dxcam" in out


def test_probe_screen_reports_enabled_model_and_hint(monkeypatch, capsys):
    from vat.config import AppConfig

    cfg = AppConfig()
    cfg.vision.enabled = True
    cfg.vision.model = "vision-x"
    cfg.vision.detail = "low"
    cfg.vision.max_per_match = 7
    setup_check._probe_screen(cfg)
    out = capsys.readouterr().out
    assert "vision-x" in out and "detail=low" in out and "7 lần/trận" in out
    assert "--check-screen" in out


def test_probe_screen_flags_missing_pillow_as_failure(monkeypatch, capsys):
    from vat.config import AppConfig

    real_import = setup_check.importlib.import_module

    def fake_import(name):
        if name == "PIL":
            raise ImportError("no PIL")
        return real_import(name)

    monkeypatch.setattr(setup_check.importlib, "import_module", fake_import)
    setup_check._probe_screen(AppConfig())
    out = capsys.readouterr().out
    assert setup_check.FAIL in out and "Pillow" in out and 'pip install -e ".[vision]"' in out


def test_probe_ptt_disabled_is_safe_by_default(capsys):
    from vat.config import AppConfig

    setup_check._probe_ptt(AppConfig(), platform="win32")
    out = capsys.readouterr().out
    assert "đang tắt" in out and "PTT-only" in out and "Voice Activity" in out
    assert setup_check.FAIL not in out


def test_probe_ptt_enabled_only_on_windows(capsys):
    from vat.config import AppConfig

    cfg = AppConfig()
    cfg.ptt.enabled = True
    setup_check._probe_ptt(cfg, platform="linux")
    out = capsys.readouterr().out
    assert setup_check.FAIL in out and "chỉ hoạt động trên Windows" in out

    setup_check._probe_ptt(cfg, platform="win32")
    out = capsys.readouterr().out
    assert "đang bật" in out and "phím V" in out and "20s" in out
    assert "rủi ro" in out and "foreground" in out


def test_run_check_screen_success_prints_info_and_writes_nothing(monkeypatch, capsys, tmp_path):
    import vat.__main__ as main_mod
    import vat.vision.capture as capture_mod
    from vat.vision.capture import ScreenFrame

    calls = []

    def fake_capture(**kwargs):
        calls.append(kwargs)
        return ScreenFrame(jpeg=b"\xff\xd8" + b"x" * 50 + b"\xff\xd9", width=1280, height=720, backend="fake")

    monkeypatch.setattr(capture_mod, "capture_screen_jpeg", fake_capture)
    monkeypatch.chdir(tmp_path)
    code = main_mod._run_check_screen()
    out = capsys.readouterr().out
    assert code == 0
    assert calls == [{"max_width": 1280, "quality": 80}]
    assert "backend=fake" in out and "1280x720" in out and "không lưu file" in out
    assert list(tmp_path.iterdir()) == []


def test_run_check_screen_capture_error_returns_2(monkeypatch, capsys):
    import vat.__main__ as main_mod
    import vat.vision.capture as capture_mod
    from vat.vision.capture import CaptureUnavailable

    def fail(**kwargs):
        raise CaptureUnavailable("headless")

    monkeypatch.setattr(capture_mod, "capture_screen_jpeg", fail)
    code = main_mod._run_check_screen()
    err = capsys.readouterr().err
    assert code == 2 and "Không chụp được màn hình" in err and "headless" in err


def test_run_check_screen_unexpected_error_returns_2(monkeypatch, capsys):
    import vat.__main__ as main_mod
    import vat.vision.capture as capture_mod

    def boom(**kwargs):
        raise RuntimeError("driver crash")

    monkeypatch.setattr(capture_mod, "capture_screen_jpeg", boom)
    code = main_mod._run_check_screen()
    err = capsys.readouterr().err
    assert code == 2 and "driver crash" in err


class _FakeWinPtt:
    foreground = ""

    def __init__(self):
        if isinstance(self.foreground, Exception):
            raise self.foreground

    def foreground_process(self):
        return self.foreground


def test_run_check_ptt_valorant_foreground(monkeypatch, capsys):
    import vat.__main__ as main_mod
    import vat.audio.ptt as ptt_mod

    class Fake(_FakeWinPtt):
        foreground = r"C:\Riot Games\VALORANT\live\VALORANT-Win64-Shipping.exe"

    monkeypatch.setattr(ptt_mod, "WindowsPttBackend", Fake)
    code = main_mod._run_check_ptt()
    out = capsys.readouterr().out
    assert code == 0 and "VALORANT đang foreground" in out and "SendInput" in out


def test_run_check_ptt_other_foreground_and_empty(monkeypatch, capsys):
    import vat.__main__ as main_mod
    import vat.audio.ptt as ptt_mod

    class Other(_FakeWinPtt):
        foreground = r"C:\Windows\explorer.exe"

    monkeypatch.setattr(ptt_mod, "WindowsPttBackend", Other)
    code = main_mod._run_check_ptt()
    out = capsys.readouterr().out
    assert code == 0 and "không phải VALORANT" in out

    class Empty(_FakeWinPtt):
        foreground = ""

    monkeypatch.setattr(ptt_mod, "WindowsPttBackend", Empty)
    code = main_mod._run_check_ptt()
    assert code == 2


def test_run_check_ptt_non_windows_reports_clear_error(monkeypatch, capsys):
    import vat.__main__ as main_mod
    import vat.audio.ptt as ptt_mod

    class Boom(_FakeWinPtt):
        foreground = RuntimeError("Auto-PTT chỉ hoạt động trên Windows.")

    monkeypatch.setattr(ptt_mod, "WindowsPttBackend", Boom)
    code = main_mod._run_check_ptt()
    err = capsys.readouterr().err
    assert code == 2 and "Không kiểm tra được PTT" in err and "Windows" in err


def test_cli_check_screen_and_ptt_dispatch_without_config(monkeypatch):
    import vat.__main__ as main_mod

    calls = []
    monkeypatch.setattr(main_mod, "_run_check_screen", lambda: calls.append("screen") or 7)
    monkeypatch.setattr(main_mod, "_run_check_ptt", lambda: calls.append("ptt") or 9)
    assert main_mod.main(["--check-screen"]) == 7
    assert main_mod.main(["--check-ptt"]) == 9
    assert calls == ["screen", "ptt"]


def test_cli_help_lists_v030_smoke_flags(capsys):
    import vat.__main__ as main_mod

    try:
        main_mod.main(["--help"])
        raise AssertionError("--help phải thoát bằng SystemExit")
    except SystemExit as exc:
        assert exc.code == 0
    out = capsys.readouterr().out
    assert "--check-screen" in out and "--check-ptt" in out
    assert "không lưu" in out and "không gửi API" in out
