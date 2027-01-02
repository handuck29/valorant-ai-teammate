"""v0.7.1: lỗi thiếu/nạp thư viện rõ nguyên nhân, không spam dashboard."""

import sys
import threading
import time
import types
from pathlib import Path

import numpy as np
import pytest
from starlette.testclient import TestClient

from vat import bootstrap, deps, diagnostics, setup_check
from vat.audio import devices as audio_devices
from vat.audio.capture import LoopbackCapture, MicCapture
from vat.audio.mixer import CableOutput
from vat.audio.player import VoicePlayer
from vat.audio.runtime import TTSWorker
from vat.config import AppConfig, AudioConfig, GateConfig, MayConfig, load_config
from vat.pipeline.gate import Gate
from vat.pipeline.session import Session
from vat.pipeline.stt import STTEngine
from vat.providers.base import ProviderError, ProviderStatus
from vat.providers.fake import FakeProvider
from vat.ui.server import AppState, create_app
from vat.vision.capture import CaptureDependencyError, RawFrame, encode_screen_frame


def _frozen(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)


def _unfrozen(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)


def _state(tmp_path):
    cfg = load_config(tmp_path / "config.toml")
    return AppState(
        config=cfg,
        session=Session(cfg.gate),
        gate=Gate(cfg.may),
    )


def _wait_until(pred, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return False


# ---------------------------------------------------------------------------
# Thông báo import: bản .exe không hướng dẫn pip, phân biệt thiếu module vs DLL
# ---------------------------------------------------------------------------
def test_describe_import_failure_frozen_missing_module_no_pip():
    exc = ModuleNotFoundError("No module named 'sounddevice'", name="sounddevice")
    text = deps.describe_import_failure(
        "sounddevice/PortAudio",
        exc,
        purpose="âm thanh",
        frozen=True,
    )
    assert "Bản .exe" in text and "sounddevice/PortAudio" in text
    assert "pip install" not in text
    assert "--check-libs" in text and "ModuleNotFoundError" in text


def test_describe_import_failure_frozen_dll_error_mentions_dll():
    exc = OSError("DLL load failed while importing _sounddevice: The specified module could not be found")
    text = deps.describe_import_failure(
        "sounddevice/PortAudio",
        exc,
        purpose="âm thanh",
        frozen=True,
    )
    assert "DLL" in text and "pip install" not in text
    assert "--check-libs" in text


def test_describe_import_failure_source_keeps_pip_hint():
    exc = ModuleNotFoundError("No module named 'sounddevice'", name="sounddevice")
    text = deps.describe_import_failure(
        "sounddevice",
        exc,
        purpose="âm thanh",
        install_hint='pip install -e ".[windows]"',
        frozen=False,
    )
    assert "Thiếu thư viện sounddevice" in text
    assert 'pip install -e ".[windows]"' in text


def test_describe_import_failure_source_load_error_not_misreported_as_missing():
    exc = ImportError("DLL load failed while importing _sounddevice")
    text = deps.describe_import_failure(
        "sounddevice",
        exc,
        purpose="âm thanh",
        install_hint='pip install -e ".[windows]"',
        frozen=False,
    )
    assert "Thiếu thư viện" not in text
    assert "Không nạp được thư viện" in text and "Cài lại" in text


# ---------------------------------------------------------------------------
# TTS: chẩn đoán ffmpeg/edge-tts không chỉ pip trong bản .exe
# ---------------------------------------------------------------------------
def test_tts_ffmpeg_diagnostic_frozen_missing_module_and_broken_bundle(monkeypatch):
    _frozen(monkeypatch)
    from vat.pipeline import tts

    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    exe, reason = tts.ffmpeg_diagnostic()
    assert exe is None
    assert "imageio-ffmpeg" in reason and "Bản .exe" in reason
    assert "pip install" not in reason

    broken = types.ModuleType("imageio_ffmpeg")

    def boom():
        raise RuntimeError("Access is denied")

    broken.get_ffmpeg_exe = boom
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", broken)
    exe, reason = tts.ffmpeg_diagnostic()
    assert exe is None
    assert "Access is denied" in reason and "--check-libs" in reason
    assert "pip install" not in reason


def test_edge_speak_frozen_missing_edge_tts_no_pip(monkeypatch):
    _frozen(monkeypatch)
    monkeypatch.setitem(sys.modules, "edge_tts", None)
    from vat.pipeline.tts import _edge_speak

    with pytest.raises(ProviderError) as e:
        next(_edge_speak("chào", "vi-VN-HoaiMyNeural"))
    msg = str(e.value)
    assert "edge-tts" in msg and "Bản .exe" in msg
    assert "pip install" not in msg and "--check-libs" in msg


# ---------------------------------------------------------------------------
# STT: message bản .exe + gộp lỗi lặp + tự xoá khi hồi phục
# ---------------------------------------------------------------------------
class _NoSTT(FakeProvider):
    def transcribe(self, *a, **kw):
        raise ProviderError("404")


def test_stt_frozen_failure_message_has_no_pip_and_names_provider(monkeypatch):
    _frozen(monkeypatch)
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    seen = []
    e = STTEngine(_NoSTT(), on_error=seen.append)
    assert e.transcribe(b"\x00" * 100, source="mic") is None
    assert len(seen) == 1
    assert "pip install" not in seen[0]
    assert "faster-whisper" in seen[0]
    assert "API key" in seen[0] and "OpenAI" in seen[0]


def test_stt_dedupes_repeated_errors_and_recovers(monkeypatch):
    state = {"fail": True}

    def local(pcm, **kw):
        if state["fail"]:
            raise RuntimeError("no model")
        return "ê may vào A"

    monkeypatch.setattr("vat.pipeline.stt._local_transcribe", local)
    errors: list[str] = []
    recovered: list[bool] = []
    e = STTEngine(
        _NoSTT(),
        on_error=errors.append,
        on_recovered=lambda: recovered.append(True),
    )
    for _ in range(4):
        assert e.transcribe(b"\x00" * 100, source="mic") is None
    assert len(errors) == 1 and recovered == []

    state["fail"] = False
    t = e.transcribe(b"\x00" * 100, source="mic")
    assert t is not None and t.text == "ê may vào A"
    assert recovered == [True]

    state["fail"] = True
    assert e.transcribe(b"\x00" * 100, source="mic") is None
    assert len(errors) == 2


# ---------------------------------------------------------------------------
# TTS worker: gộp lỗi lặp + hồi phục
# ---------------------------------------------------------------------------
def test_tts_worker_dedupes_failures_and_notifies_recovery():
    class FlakyTTS:
        def __init__(self):
            self.fail = True
            self.calls = 0

        def speak(self, text):
            self.calls += 1
            if self.fail:
                raise ProviderError("Không có TTS")
            yield np.full(int(24000 * 0.02), 8000, dtype=np.int16).tobytes()

    errors: list[str] = []
    recovered: list[bool] = []
    tts = FlakyTTS()
    player = VoicePlayer(sample_rate=48000, block=480)
    worker = TTSWorker(
        tts,
        player,
        on_failed=errors.append,
        on_recovered=lambda: recovered.append(True),
    )
    worker.start()
    try:
        worker.submit("một")
        assert _wait_until(lambda: errors)
        worker.submit("hai")
        assert _wait_until(lambda: tts.calls >= 2)
        time.sleep(0.05)
        assert len(errors) == 1

        tts.fail = False
        worker.submit("ba")
        assert _wait_until(lambda: recovered)
        assert recovered == [True]

        tts.fail = True
        worker.submit("bốn")
        assert _wait_until(lambda: len(errors) == 2)
    finally:
        worker.stop()


# ---------------------------------------------------------------------------
# AppState: không ghi lỗi lặp, xoá đúng nguồn khi hồi phục
# ---------------------------------------------------------------------------
def test_app_state_dedupes_errors_and_clear_error_by_source(tmp_path):
    st = _state(tmp_path)
    st.note_error("Không nghe được", source="stt")
    st.note_error("Không nghe được", source="stt")
    assert len(st.transcript) == 1
    assert st.last_error == "Không nghe được" and st.last_error_source == "stt"

    st.clear_error(source="tts")
    assert st.last_error == "Không nghe được"

    st.clear_error(source="stt")
    assert st.last_error == "" and st.last_error_source == ""
    client = TestClient(create_app(st))
    assert client.get("/api/status").json()["last_error"] == ""

    # Same message after recovery is a new event and appears again.
    st.note_error("Không nghe được", source="stt")
    assert len(st.transcript) == 2


# ---------------------------------------------------------------------------
# Thiết bị âm thanh: lỗi import trong .exe không chỉ pip
# ---------------------------------------------------------------------------
def test_cable_output_frozen_missing_sounddevice_no_pip(monkeypatch):
    _frozen(monkeypatch)
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    from vat.audio.devices import DeviceError

    with pytest.raises(DeviceError) as e:
        CableOutput("CABLE Input", sample_rate=48000).start()
    msg = str(e.value)
    assert "Bản .exe" in msg and "sounddevice" in msg
    assert "pip install" not in msg and "--check-libs" in msg


def test_cable_output_source_missing_sounddevice_keeps_pip(monkeypatch):
    _unfrozen(monkeypatch)
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    from vat.audio.devices import DeviceError

    with pytest.raises(DeviceError) as e:
        CableOutput("CABLE Input", sample_rate=48000).start()
    assert "pip install" in str(e.value)


def test_audio_device_query_error_is_kept_for_setup_and_check(monkeypatch):
    _frozen(monkeypatch)
    monkeypatch.setattr(audio_devices, "_backend_error", "")
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    assert audio_devices.list_input_devices() == []
    err = audio_devices.audio_backend_error()
    assert "Bản .exe" in err and "sounddevice/PortAudio" in err
    assert "pip install" not in err


def test_mic_and_loopback_capture_frozen_import_errors(monkeypatch):
    _frozen(monkeypatch)
    from vat.audio.devices import DeviceError

    monkeypatch.setitem(sys.modules, "sounddevice", None)
    with pytest.raises(DeviceError) as mic_err:
        MicCapture(AudioConfig()).start()
    assert "micro" in str(mic_err.value) and "Bản .exe" in str(mic_err.value)
    assert "pip install" not in str(mic_err.value)

    monkeypatch.setitem(sys.modules, "pyaudiowpatch", None)
    with pytest.raises(DeviceError) as loop_err:
        LoopbackCapture(AudioConfig()).start()
    assert "PyAudioWPatch" in str(loop_err.value)
    assert "Bản .exe" in str(loop_err.value)
    assert "pip install" not in str(loop_err.value)


# ---------------------------------------------------------------------------
# Xem màn hình: lỗi frozen không chỉ pip
# ---------------------------------------------------------------------------
def test_vision_frozen_missing_dxcam_and_mss_no_pip(monkeypatch):
    _frozen(monkeypatch)
    from vat.vision import capture as cap

    monkeypatch.setitem(sys.modules, "dxcam", None)
    with pytest.raises(CaptureDependencyError) as e:
        cap._grab_dxcam()
    assert "dxcam" in str(e.value) and "Bản .exe" in str(e.value)
    assert "pip install" not in str(e.value)

    monkeypatch.setitem(sys.modules, "mss", None)
    with pytest.raises(CaptureDependencyError) as e2:
        cap._grab_mss()
    assert "mss" in str(e2.value) and "Bản .exe" in str(e2.value)
    assert "pip install" not in str(e2.value)


def test_vision_frozen_missing_pillow_no_pip(monkeypatch):
    _frozen(monkeypatch)
    monkeypatch.setitem(sys.modules, "PIL", None)
    raw = RawFrame(np.full((40, 40, 3), 120, dtype=np.uint8), "rgb", "x")
    with pytest.raises(CaptureDependencyError) as e:
        encode_screen_frame(raw)
    assert "Pillow" in str(e.value) and "Bản .exe" in str(e.value)
    assert "pip install" not in str(e.value)


# ---------------------------------------------------------------------------
# Checklist thiết lập / không tự báo thiếu mục tùy chọn liên tục
# ---------------------------------------------------------------------------
def test_check_tts_fallback_frozen_wording():
    ok, detail = bootstrap.check_tts_fallback(
        ffmpeg_lookup=lambda: None, edge_spec=False, frozen=True
    )
    assert ok is False
    assert "Bản .exe" in detail and "ffmpeg" in detail and "edge-tts" in detail
    assert "pip install" not in detail


def test_setup_items_frozen_surfaces_backend_error_and_bad_bundle(monkeypatch, tmp_path):
    cfg = load_config(tmp_path / "config.toml")
    state = types.SimpleNamespace(
        config=cfg,
        config_path=tmp_path / "config.toml",
        first_run=False,
        setup_auto=False,
        setup_job=None,
    )
    backend_error = "Bản .exe thiếu hoặc không nạp được sounddevice/PortAudio để dùng âm thanh"
    monkeypatch.setattr(audio_devices, "list_input_devices", lambda: [])
    monkeypatch.setattr(audio_devices, "_backend_error", backend_error)
    items = bootstrap._setup_items(
        state,
        platform="win32",
        app_dir=tmp_path,
        version_fn=lambda: "125.0",
        list_inputs=None,
        list_outputs=lambda: [],
        ffmpeg_lookup=lambda: None,
        edge_spec=False,
        shortcut_ok=True,
        frozen=True,
    )
    by_id = {item.id: item for item in items}
    assert by_id["microphone"].status == "error"
    assert backend_error in by_id["microphone"].detail
    assert by_id["tts"].status == "error"
    assert "pip install" not in by_id["tts"].detail
    assert "pip install" not in by_id["tts"].hint


def test_setup_ui_only_nags_for_actionable_items():
    html = (
        Path(__file__).resolve().parents[1] / "src" / "vat" / "ui" / "static" / "index.html"
    ).read_text(encoding="utf-8")
    assert (
        'const attention = missing.filter((i) => i.required || i.status === "error" || i.id === "api_key");'
        in html
    )
    assert "navCount.textContent = String(attention.length);" in html
    assert "attention.map((i) => i.label)" in html


# ---------------------------------------------------------------------------
# setup_check: thông báo frozen
# ---------------------------------------------------------------------------
def test_setup_check_probe_api_frozen_missing_stt_fails_without_pip(monkeypatch, capsys):
    _frozen(monkeypatch)

    class FakeProvider:
        def __init__(self, *a, **k):
            pass

        def check(self):
            return ProviderStatus(
                chat=True, stt=False, tts=False, models=[], detail="ok"
            )

    monkeypatch.setattr(setup_check, "OpenAICompatProvider", FakeProvider)
    ok, _detail = setup_check._probe_api(AppConfig())
    out = capsys.readouterr().out
    assert ok is False
    assert "faster-whisper" in out and "pip install" not in out


def test_setup_check_probe_screen_frozen_missing_pillow_no_pip(monkeypatch, capsys):
    _frozen(monkeypatch)
    real_import = setup_check.importlib.import_module

    def fake_import(name):
        if name == "PIL":
            raise ModuleNotFoundError("No module named 'PIL'", name="PIL")
        return real_import(name)

    monkeypatch.setattr(setup_check.importlib, "import_module", fake_import)
    setup_check._probe_screen(AppConfig())
    out = capsys.readouterr().out
    assert setup_check.FAIL in out and "Bản .exe" in out and "Pillow" in out
    assert "pip install" not in out


def test_setup_check_loopback_frozen_missing_pyaudio_no_pip(monkeypatch, capsys, tmp_path):
    _frozen(monkeypatch)
    monkeypatch.setitem(sys.modules, "pyaudiowpatch", None)
    assert setup_check._record_loopback(0.1, tmp_path / "x.wav") is False
    out = capsys.readouterr().out
    assert "Bản .exe" in out and "PyAudioWPatch" in out and "pip install" not in out


def test_setup_check_main_frozen_points_to_check_libs(monkeypatch, capsys, tmp_path):
    _frozen(monkeypatch)
    monkeypatch.setattr(setup_check, "list_input_devices", lambda: [])
    monkeypatch.setattr(setup_check, "list_output_devices", lambda: [])
    monkeypatch.setattr(setup_check, "audio_backend_error", lambda: "")
    monkeypatch.setattr(setup_check, "_record_loopback", lambda *a, **k: False)
    monkeypatch.setattr(setup_check, "_probe_api", lambda cfg: (False, "chưa có key"))
    code = setup_check.main(["--config", str(tmp_path / "none.toml")])
    out = capsys.readouterr().out
    assert code == 1
    assert "--check-libs" in out and "pip install" not in out


# ---------------------------------------------------------------------------
# --check-libs: chẩn đoán thư viện đi kèm
# ---------------------------------------------------------------------------
def _dummy_importer(raise_for=(), *, bundled_ffmpeg=r"C:\May\ffmpeg.exe"):
    def importer(name):
        if name in raise_for:
            raise ModuleNotFoundError(f"No module named '{name}'", name=name)
        mod = types.ModuleType(name)
        mod.__version__ = "1.2.3"
        if name == "imageio_ffmpeg":
            mod.get_ffmpeg_exe = lambda: bundled_ffmpeg
        return mod

    return importer


def test_diagnostics_all_ok_frozen_includes_bundled_ffmpeg():
    checks = diagnostics.run_library_checks(
        platform_name="win32",
        frozen=True,
        importer=_dummy_importer(),
        ffmpeg_diagnostic=lambda: (r"C:\May\ffmpeg.exe", ""),
    )
    assert all(c.status == diagnostics.OK_STATUS for c in checks)
    assert any(c.name == "ffmpeg (bản đi kèm)" for c in checks)
    report = diagnostics.format_report(
        checks, platform_name="win32", frozen=True, python_version="3.12.0"
    )
    assert "Mọi thư viện đều nạp được" in report
    assert "bản .exe đóng gói" in report


def test_diagnostics_frozen_failure_no_pip_and_identifies_component():
    checks = diagnostics.run_library_checks(
        platform_name="win32",
        frozen=True,
        importer=_dummy_importer(raise_for={"sounddevice", "dxcam"}),
        ffmpeg_diagnostic=lambda: (r"C:\May\ffmpeg.exe", ""),
    )
    by_name = {c.name: c for c in checks}
    assert by_name["sounddevice/PortAudio"].status == diagnostics.FAIL_STATUS
    assert by_name["dxcam"].status == diagnostics.WARN_STATUS
    assert by_name["ffmpeg (bản đi kèm)"].status == diagnostics.OK_STATUS
    report = diagnostics.format_report(
        checks, platform_name="win32", frozen=True, python_version="3.12.0"
    )
    assert "pip install" not in report
    assert "[x]" in report and "sounddevice/PortAudio" in report
    assert "Bản .exe" in report and "--check-libs" in report


def test_diagnostics_frozen_missing_faster_whisper_is_expected_skip():
    checks = diagnostics.run_library_checks(
        platform_name="win32",
        frozen=True,
        importer=_dummy_importer(raise_for={"faster_whisper"}),
        ffmpeg_diagnostic=lambda: (r"C:\May\ffmpeg.exe", ""),
    )
    by_name = {c.name: c for c in checks}
    assert by_name["faster-whisper"].status == diagnostics.SKIP_STATUS
    assert not [c for c in checks if c.status == diagnostics.FAIL_STATUS]
    report = diagnostics.format_report(
        checks, platform_name="win32", frozen=True, python_version="3.12.0"
    )
    assert "pip install" not in report


def test_diagnostics_frozen_bundled_ffmpeg_failure_flagged():
    checks = diagnostics.run_library_checks(
        platform_name="win32",
        frozen=True,
        importer=_dummy_importer(raise_for={"imageio_ffmpeg"}),
        ffmpeg_diagnostic=lambda: (r"C:\Windows\ffmpeg.exe", ""),
    )
    by_name = {c.name: c for c in checks}
    assert by_name["imageio-ffmpeg"].status == diagnostics.FAIL_STATUS
    assert by_name["ffmpeg (bản đi kèm)"].status == diagnostics.FAIL_STATUS
    report = diagnostics.format_report(
        checks, platform_name="win32", frozen=True, python_version="3.12.0"
    )
    assert "ffmpeg (bản đi kèm)" in report and "pip install" not in report


def test_diagnostics_source_missing_sounddevice_keeps_pip_and_skips_windows_only():
    checks = diagnostics.run_library_checks(
        platform_name="linux",
        frozen=False,
        importer=_dummy_importer(raise_for={"sounddevice"}),
        ffmpeg_diagnostic=lambda: ("ffmpeg", ""),
    )
    by_name = {c.name: c for c in checks}
    assert by_name["PyAudioWPatch (WASAPI loopback)"].status == diagnostics.SKIP_STATUS
    sound = by_name["sounddevice/PortAudio"]
    assert sound.status == diagnostics.FAIL_STATUS
    assert 'pip install -e ".[windows]"' in sound.detail
    report = diagnostics.format_report(
        checks, platform_name="linux", frozen=False, python_version="3.12.0"
    )
    assert "chạy mã nguồn" in report


def test_run_check_libs_exit_code_and_cli_dispatch(monkeypatch, capsys):
    import vat.__main__ as main_mod

    checks = [diagnostics.LibCheck("x", diagnostics.OK_STATUS, "đã nạp", True)]
    monkeypatch.setattr(diagnostics, "run_library_checks", lambda: checks)
    monkeypatch.setattr(diagnostics, "format_report", lambda c: "REPORT " + str(len(c)))
    assert main_mod._run_check_libs() == 0
    assert "REPORT 1" in capsys.readouterr().out

    failed = [diagnostics.LibCheck("x", diagnostics.FAIL_STATUS, "hỏng", True)]
    monkeypatch.setattr(diagnostics, "run_library_checks", lambda: failed)
    monkeypatch.setattr(diagnostics, "format_report", lambda c: "BAD")
    assert main_mod._run_check_libs() == 2
    assert "BAD" in capsys.readouterr().out

    monkeypatch.setattr(main_mod, "_run_check_libs", lambda: 5)
    assert main_mod.main(["--check-libs"]) == 5


def test_run_check_desktop_frozen_missing_webview_no_pip(monkeypatch, capsys):
    import vat.__main__ as main_mod
    from vat import desktop

    _frozen(monkeypatch)
    monkeypatch.setattr(main_mod.sys, "platform", "linux")
    monkeypatch.setattr(desktop, "webview_module", lambda: None)
    assert main_mod._run_check_desktop() == 2
    err = capsys.readouterr().err
    assert "pywebview" in err and "--check-libs" in err and "pip install" not in err


def test_cli_help_lists_check_libs(capsys):
    import vat.__main__ as main_mod

    try:
        main_mod.main(["--help"])
        raise AssertionError("--help phải thoát bằng SystemExit")
    except SystemExit as exc:
        assert exc.code == 0
    assert "--check-libs" in capsys.readouterr().out


def test_version_bumped_and_docs_mention_check_libs():
    import vat

    root = Path(__file__).resolve().parents[1]
    assert vat.__version__ == "0.8.0"
    assert 'version = "0.8.0"' in (root / "pyproject.toml").read_text(encoding="utf-8")
    html = (root / "src" / "vat" / "ui" / "static" / "index.html").read_text(encoding="utf-8")
    assert "May v0.8.0" in html
    assert "--check-libs" in (root / "README.md").read_text(encoding="utf-8")
    assert "--check-libs" in (root / "HUONG-DAN.md").read_text(encoding="utf-8")
