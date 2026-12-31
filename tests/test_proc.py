"""Ẩn cửa sổ CMD của mọi tiến trình con trên Windows (v0.7.0)."""

import subprocess
import sys

import pytest

from vat import proc


def test_hidden_kwargs_empty_off_windows(monkeypatch):
    monkeypatch.setattr(proc, "IS_WINDOWS", False)
    assert proc.hidden_process_kwargs() == {}


def test_hidden_kwargs_windows_sets_no_window_and_hide(monkeypatch):
    class FakeStartup:
        def __init__(self):
            self.dwFlags = 0
            self.wShowWindow = 1

    monkeypatch.setattr(proc, "IS_WINDOWS", True)
    monkeypatch.setattr(subprocess, "STARTUPINFO", FakeStartup, raising=False)

    kwargs = proc.hidden_process_kwargs()

    assert kwargs["creationflags"] == proc.CREATE_NO_WINDOW == 0x08000000
    info = kwargs["startupinfo"]
    assert info.wShowWindow == 0
    assert info.dwFlags & 1  # STARTF_USESHOWWINDOW


def test_hidden_kwargs_windows_without_startupinfo(monkeypatch):
    monkeypatch.setattr(proc, "IS_WINDOWS", True)
    monkeypatch.setattr(subprocess, "STARTUPINFO", None, raising=False)
    kwargs = proc.hidden_process_kwargs()
    assert kwargs == {"creationflags": proc.CREATE_NO_WINDOW}


def test_watchdog_spawn_passes_hidden_kwargs(monkeypatch, tmp_path):
    import vat.__main__ as main_mod
    from vat.config import load_config

    seen = {}

    class FakePopen:
        def __init__(self, argv, **kw):
            seen["argv"] = argv
            seen["kw"] = kw

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    sentinel = object()
    monkeypatch.setattr(proc, "hidden_process_kwargs", lambda: {"startupinfo": sentinel})

    cfg = load_config(tmp_path / "c.toml")
    assert main_mod._spawn_watchdog(cfg) is not None
    assert seen["kw"]["startupinfo"] is sentinel


def test_run_command_passes_hidden_kwargs(monkeypatch, tmp_path):
    import vat.pc_agent.executor as executor

    seen = {}

    class FakeCompleted:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(args, **kw):
        seen["args"] = args
        seen["kw"] = kw
        return FakeCompleted()

    monkeypatch.setattr(executor, "validate_command", lambda argv, **kw: list(argv))
    monkeypatch.setattr(executor, "clamp_timeout", lambda value: value)
    sentinel = object()
    monkeypatch.setattr(proc, "hidden_process_kwargs", lambda: {"startupinfo": sentinel})
    monkeypatch.setattr(subprocess, "run", fake_run)

    result = executor.run_command(["python", "-V"], root=tmp_path)

    assert result.returncode == 0
    assert seen["kw"]["startupinfo"] is sentinel


def test_process_manager_start_passes_hidden_kwargs(monkeypatch, tmp_path):
    import vat.pc_agent.executor as executor

    seen = {}

    class FakeProc:
        pid = 4321
        stdout = iter(())

        def poll(self):
            return None

    def fake_popen(args, **kw):
        seen["args"] = args
        seen["kw"] = kw
        return FakeProc()

    monkeypatch.setattr(executor, "validate_command", lambda argv, **kw: list(argv))
    sentinel = object()
    monkeypatch.setattr(proc, "hidden_process_kwargs", lambda: {"startupinfo": sentinel})
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    manager = executor.ProcessManager(tmp_path)
    result = manager.start(["python", "-m", "http.server"], name="demo")

    assert result["started"] is True
    assert seen["kw"]["startupinfo"] is sentinel
    assert seen["kw"]["cwd"] == str(tmp_path)


def test_control_open_app_passes_hidden_kwargs(monkeypatch, tmp_path):
    from vat.control import desktop as ctl_desktop

    seen = {}

    class FakePopen:
        def __init__(self, argv, **kw):
            seen["argv"] = argv
            seen["kw"] = kw

    monkeypatch.setattr(ctl_desktop.os, "startfile", lambda *a, **k: (_ for _ in ()).throw(OSError("no")), raising=False)
    monkeypatch.setattr(ctl_desktop.shutil, "which", lambda cmd: "/fake/" + cmd)
    monkeypatch.setattr(ctl_desktop.subprocess, "Popen", FakePopen)
    sentinel = object()
    monkeypatch.setattr(proc, "hidden_process_kwargs", lambda: {"startupinfo": sentinel})

    backend = object.__new__(ctl_desktop.WindowsDesktopBackend)
    message = backend.open_app("notepad")

    assert "Đã mở notepad" in message
    assert seen["argv"] == ["/fake/notepad.exe"]
    assert seen["kw"]["startupinfo"] is sentinel
    assert seen["kw"]["close_fds"] is True


def test_control_open_app_known_path_passes_hidden_kwargs(monkeypatch, tmp_path):
    from vat.control import desktop as ctl_desktop

    seen = {}

    class FakePopen:
        def __init__(self, argv, **kw):
            seen["argv"] = argv
            seen["kw"] = kw

    exe = tmp_path / "custom.exe"
    exe.write_text("x", encoding="utf-8")
    monkeypatch.setattr(ctl_desktop.os, "startfile", lambda *a, **k: (_ for _ in ()).throw(OSError("no")), raising=False)
    monkeypatch.setattr(ctl_desktop.shutil, "which", lambda cmd: None)
    monkeypatch.setattr(ctl_desktop, "_known_app_paths", lambda app: [exe])
    monkeypatch.setattr(ctl_desktop.subprocess, "Popen", FakePopen)
    sentinel = object()
    monkeypatch.setattr(proc, "hidden_process_kwargs", lambda: {"startupinfo": sentinel})

    backend = object.__new__(ctl_desktop.WindowsDesktopBackend)
    message = backend.open_app("notepad")

    assert "Đã mở notepad" in message
    assert seen["argv"] == [str(exe)]
    assert seen["kw"]["startupinfo"] is sentinel


def test_edge_tts_ffmpeg_passes_hidden_kwargs(monkeypatch):
    import types

    import vat.pipeline.tts as tts

    class FakeCommunicate:
        def __init__(self, *a, **kw):
            pass

        async def stream(self):
            yield {"type": "audio", "data": b"mp3-bytes"}

    fake_edge = types.SimpleNamespace(Communicate=FakeCommunicate)
    monkeypatch.setitem(sys.modules, "edge_tts", fake_edge)
    monkeypatch.setattr(tts, "ffmpeg_path", lambda: "ffmpeg")
    sentinel = object()
    monkeypatch.setattr(proc, "hidden_process_kwargs", lambda: {"startupinfo": sentinel})

    seen = {}

    class FakeCompleted:
        stdout = b"pcm-bytes"

    def fake_run(args, **kw):
        seen["args"] = args
        seen["kw"] = kw
        return FakeCompleted()

    monkeypatch.setattr(subprocess, "run", fake_run)

    chunks = list(tts._edge_speak("xin chào", "vi-VN-HoaiMyNeural"))

    assert chunks == [b"pcm-bytes"]
    assert seen["args"][0] == "ffmpeg"
    assert seen["kw"]["startupinfo"] is sentinel
    assert seen["kw"]["stdout"] == subprocess.PIPE


@pytest.mark.parametrize(
    "relative,needle",
    [
        ("src/vat/pipeline/tts.py", "**hidden_process_kwargs()"),
        ("src/vat/pc_agent/executor.py", "**hidden_process_kwargs()"),
        ("src/vat/control/desktop.py", "**hidden_process_kwargs()"),
        ("src/vat/bootstrap.py", "**hidden_process_kwargs()"),
        ("src/vat/__main__.py", "**hidden_process_kwargs()"),
    ],
)
def test_every_subprocess_call_site_is_wired(relative, needle):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    text = (root / relative).read_text(encoding="utf-8")
    assert needle in text
