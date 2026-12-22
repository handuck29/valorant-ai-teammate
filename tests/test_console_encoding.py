"""Console Windows mặc định là cp1252: in tiếng Việt sẽ crash nếu không đổi encoding."""

import io
import sys

import vat.__main__ as main_mod


def test_console_helpers_do_not_crash_on_cp1252(monkeypatch):
    raw_out = io.BytesIO()
    raw_err = io.BytesIO()
    stream_out = io.TextIOWrapper(raw_out, encoding="cp1252", errors="strict")
    stream_err = io.TextIOWrapper(raw_err, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", stream_out)
    monkeypatch.setattr(sys, "stderr", stream_err)

    # Existing wrapped stream: reconfigure in place (both attributes must work).
    assert main_mod.ensure_utf8_console() is True
    # Now printing Vietnamese must not raise.
    print("May — đồng đội AI cho Valorant")
    stream_out.flush()
    assert "May".encode() in raw_out.getvalue()


def test_ensure_utf8_console_handles_missing_stream(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert main_mod.ensure_utf8_console() is True


def test_ensure_utf8_console_tolerates_in_memory_stream(monkeypatch):
    """pytest's capture streams may not support reconfigure — must not crash."""
    import io

    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    assert main_mod.ensure_utf8_console() is True


def test_help_prints_without_unicode_error(monkeypatch, capsys):
    """`MayValorant.exe --help` is the first thing a user runs on Windows."""
    import pytest

    with pytest.raises(SystemExit) as e:
        main_mod.main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "Valorant" in out
