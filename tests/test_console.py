"""Stdio an toàn cho bản .exe không console + thông báo lỗi gốc (v0.7.0)."""

import io
import sys
import types
from pathlib import Path

from vat import console


def test_noop_when_streams_present(monkeypatch):
    out, err, inp = io.StringIO(), io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr(sys, "stdin", inp)
    assert console.ensure_runtime_stdio(is_windows=False) is False
    assert sys.stdout is out and sys.stderr is err and sys.stdin is inp


def test_restores_streams_from_log_file(monkeypatch, tmp_path):
    log = tmp_path / "logs" / "console.log"
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(sys, "stdin", None)

    assert console.ensure_runtime_stdio(log, is_windows=False) is True
    assert sys.stdout is not None and sys.stderr is not None and sys.stdin is not None
    print("xin chào console")
    sys.stdout.flush()
    assert "xin chào console" in log.read_text(encoding="utf-8")
    sys.stdout.close()
    sys.stderr.close()
    sys.stdin.close()


def test_prefers_parent_console_on_windows(monkeypatch, tmp_path):
    out, err, inp = io.StringIO(), io.StringIO(), io.StringIO()
    called = []

    def attach():
        called.append(True)
        monkeypatch.setattr(sys, "stdout", out)
        monkeypatch.setattr(sys, "stderr", err)
        monkeypatch.setattr(sys, "stdin", inp)
        return True

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(sys, "stdin", None)

    assert console.ensure_runtime_stdio(tmp_path / "c.log", is_windows=True, attach_console=attach) is True
    assert called == [True]
    assert sys.stdout is out and sys.stderr is err and sys.stdin is inp


def test_falls_back_to_log_when_attach_fails(monkeypatch, tmp_path):
    log = tmp_path / "console.log"
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(sys, "stdin", None)

    assert console.ensure_runtime_stdio(log, is_windows=True, attach_console=lambda: False) is True
    assert sys.stdout is not None and sys.stderr is not None
    print("fallback log")
    sys.stdout.flush()
    assert "fallback log" in log.read_text(encoding="utf-8")
    sys.stdout.close()
    sys.stderr.close()
    sys.stdin.close()


def test_write_crash_log_appends_and_returns_path(tmp_path):
    path = tmp_path / "logs" / "crash.log"
    first = console.write_crash_log("boom 1", path)
    second = console.write_crash_log("boom 2", path)
    assert first == second == path
    text = path.read_text(encoding="utf-8")
    assert "boom 1" in text and "boom 2" in text
    assert text.count("=====") >= 2


def test_write_crash_log_failure_returns_none(tmp_path):
    # A directory at the target path cannot be opened as a file.
    target = tmp_path / "crash.log"
    target.mkdir()
    assert console.write_crash_log("boom", target) is None


def test_native_message_non_windows_returns_zero():
    assert console.native_message("T", "M", is_windows=False) == 0


def test_native_message_windows_uses_message_box(monkeypatch):
    seen = {}

    def box(hwnd, text, title, style):
        seen.update(hwnd=hwnd, text=text, title=title, style=style)
        return 1

    fake_ctypes = types.SimpleNamespace(
        windll=types.SimpleNamespace(user32=types.SimpleNamespace(MessageBoxW=box))
    )
    monkeypatch.setitem(sys.modules, "ctypes", fake_ctypes)
    assert console.native_message("May", "Lỗi khởi động", 0x10, is_windows=True) == 1
    assert seen == {"hwnd": None, "text": "Lỗi khởi động", "title": "May", "style": 0x10}


def test_native_message_windows_failure_is_swallowed(monkeypatch):
    fake_ctypes = types.SimpleNamespace(windll=None)
    monkeypatch.setitem(sys.modules, "ctypes", fake_ctypes)
    assert console.native_message("May", "Lỗi", is_windows=True) == 0


def test_entry_writes_crash_log_and_reports_on_base_exception(monkeypatch, tmp_path, capsys):
    import vat.__main__ as main_mod

    crash = tmp_path / "crash.log"
    messages = []
    monkeypatch.setattr(console, "ensure_runtime_stdio", lambda: False)
    monkeypatch.setattr(console, "write_crash_log", lambda detail: crash if detail else None)
    monkeypatch.setattr(console, "native_message", lambda *a, **k: messages.append((a, k)) or 1)

    def explode():
        raise RuntimeError("không thể khởi động")

    monkeypatch.setattr(main_mod, "main", explode)

    assert main_mod._entry() == 1
    assert messages and messages[0][0][0] == "May — lỗi khởi động"
    assert "crash.log" in messages[0][0][1]


def test_entry_passthrough_system_exit(monkeypatch):
    import vat.__main__ as main_mod

    monkeypatch.setattr(console, "ensure_runtime_stdio", lambda: False)

    def exit_main():
        raise SystemExit(3)

    monkeypatch.setattr(main_mod, "main", exit_main)
    try:
        main_mod._entry()
    except SystemExit as exc:
        assert exc.code == 3
    else:  # pragma: no cover
        raise AssertionError("SystemExit must propagate")
