"""Bản .exe (PyInstaller) phải giữ config/logs cạnh file exe và tự spawn watchdog."""

import sys

import vat.__main__ as main_mod
from vat import paths
from vat.config import default_config_path
from vat.pipeline.brain import load_persona


def _frozen(monkeypatch, exe_dir):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "MayValorant.exe"))
    monkeypatch.chdir("/")  # cwd must not matter


def test_app_dir_is_exe_folder_when_frozen(monkeypatch, tmp_path):
    _frozen(monkeypatch, tmp_path)
    assert paths.app_dir() == tmp_path


def test_app_dir_is_cwd_when_not_frozen(monkeypatch, tmp_path):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.chdir(tmp_path)
    assert paths.app_dir() == tmp_path


def test_config_next_to_exe_when_frozen(monkeypatch, tmp_path):
    _frozen(monkeypatch, tmp_path)
    assert default_config_path() == tmp_path / "config.toml"


def test_persona_next_to_exe_when_frozen(monkeypatch, tmp_path):
    _frozen(monkeypatch, tmp_path)
    (tmp_path / "persona.md").write_text("Bạn là May bản exe.", encoding="utf-8")
    assert load_persona() == "Bạn là May bản exe."


def test_watchdog_uses_exe_flag_when_frozen(monkeypatch, tmp_path):
    """`python -m vat.audio.helper` cannot work inside a one-file exe."""
    import subprocess

    captured = []

    class FakePopen:
        def __init__(self, argv, *a, **kw):
            captured.append(list(argv))

        def terminate(self):
            pass

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    _frozen(monkeypatch, tmp_path)

    from vat.config import load_config

    cfg = load_config(tmp_path / "c.toml")
    cfg.audio.mic_device = "Mic"
    main_mod._spawn_watchdog(cfg, cable_device="CABLE Input")

    assert len(captured) == 1
    argv = captured[0]
    assert argv[0].endswith("MayValorant.exe")
    assert "--watchdog-helper" in argv
    assert "-m" not in argv
    assert "--cable" in argv


def test_watchdog_helper_flag_dispatches_before_argparse(monkeypatch):
    """`--watchdog-helper` must not reach the main parser (unknown option)."""
    seen = {}

    def fake_helper(argv):
        seen["argv"] = argv
        return 0

    import vat.audio.helper as helper

    monkeypatch.setattr(helper, "main", fake_helper)
    code = main_mod.main(["--watchdog-helper", "--parent-pid", "123"])
    assert code == 0
    assert seen["argv"] == ["--parent-pid", "123"]
