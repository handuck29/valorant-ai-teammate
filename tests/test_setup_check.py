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
