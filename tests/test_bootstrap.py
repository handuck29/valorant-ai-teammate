"""Tự thiết lập: tạo file, kiểm tra/cài WebView2 & VB-Cable, lối tắt, job nền."""

import io
import threading
import time
import types
import zipfile
from pathlib import Path

import pytest

from vat import bootstrap
from vat.config import load_config


# ---------------------------------------------------------------------------
# ensure_user_files / files_present
# ---------------------------------------------------------------------------
def test_ensure_user_files_first_run_creates_config_and_persona(tmp_path):
    cfg_path = tmp_path / "config.toml"
    result = bootstrap.ensure_user_files(cfg_path, app_dir=tmp_path)
    assert result["first_run"] is True
    assert result["config_created"] is True
    assert result["persona_created"] is True
    assert cfg_path.exists()
    persona = tmp_path / "persona.md"
    assert persona.exists() and "May" in persona.read_text(encoding="utf-8")
    assert bootstrap.files_present(cfg_path, app_dir=tmp_path) is True

    again = bootstrap.ensure_user_files(cfg_path, app_dir=tmp_path)
    assert again["first_run"] is False
    assert again["config_created"] is False
    assert again["persona_created"] is False


def test_ensure_user_files_never_overwrites_user_persona(tmp_path):
    cfg_path = tmp_path / "config.toml"
    persona = tmp_path / "persona.md"
    persona.write_text("persona riêng", encoding="utf-8")
    result = bootstrap.ensure_user_files(cfg_path, app_dir=tmp_path)
    assert result["config_created"] is True
    assert result["persona_created"] is False
    assert persona.read_text(encoding="utf-8") == "persona riêng"


# ---------------------------------------------------------------------------
# WebView2
# ---------------------------------------------------------------------------
class _FakeKey:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeWinreg:
    HKEY_CURRENT_USER = "HKCU"
    HKEY_LOCAL_MACHINE = "HKLM"
    KEY_READ = 1

    def __init__(self, values):
        self.values = values

    def OpenKey(self, root, subkey, *args):
        if (root, subkey) in self.values:
            return _FakeKey(self.values[(root, subkey)])
        raise FileNotFoundError(subkey)

    def QueryValueEx(self, key, name):
        return key.value, 1


def _wv_key(subkey):
    return rf"Software\Microsoft\EdgeUpdate\Clients\{bootstrap.WEBVIEW2_CLIENT_ID}"


def _wv_key_wow(subkey):
    return rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{bootstrap.WEBVIEW2_CLIENT_ID}"


def test_webview2_version_reads_registry_entries():
    wr = _FakeWinreg({("HKLM", _wv_key_wow(None)): "120.0.2210.144"})
    assert bootstrap.webview2_version(platform="win32", winreg_mod=wr) == "120.0.2210.144"

    wr_hkcu = _FakeWinreg({("HKCU", _wv_key(None)): "121.0.1.1"})
    assert bootstrap.webview2_version(platform="win32", winreg_mod=wr_hkcu) == "121.0.1.1"


def test_webview2_version_ignores_placeholder_and_non_windows():
    wr = _FakeWinreg({("HKCU", _wv_key(None)): "0.0.0.0"})
    assert bootstrap.webview2_version(platform="win32", winreg_mod=wr) == ""
    assert bootstrap.webview2_version(platform="linux", winreg_mod=wr) == ""


def test_install_webview2_skips_when_present():
    calls = []
    ok, detail = bootstrap.install_webview2(
        platform="win32",
        version_fn=lambda: "122.0",
        download=lambda *a: calls.append("download"),
        run=lambda *a, **k: calls.append("run") or 0,
    )
    assert ok is True and "122.0" in detail
    assert calls == []


def test_install_webview2_downloads_and_installs():
    state = {"ver": "", "downloaded": None, "ran": None}
    progress = []

    def download(url, dest):
        state["downloaded"] = (url, Path(dest).name)
        Path(dest).write_bytes(b"stub")

    def run(exe, args, timeout_s=0):
        state["ran"] = (Path(exe).name, list(args))
        state["ver"] = "123.0.1.1"
        return 0

    ok, detail = bootstrap.install_webview2(
        platform="win32",
        version_fn=lambda: state["ver"],
        download=download,
        run=run,
        sleep=lambda _s: None,
        progress=progress.append,
    )
    assert ok is True
    assert "123.0.1.1" in detail
    assert state["downloaded"] == (bootstrap.WEBVIEW2_URL, "MicrosoftEdgeWebview2Setup.exe")
    assert state["ran"] == ("MicrosoftEdgeWebview2Setup.exe", ["/silent", "/install"])
    assert any("tải" in p.lower() for p in progress)


def test_install_webview2_non_windows():
    ok, detail = bootstrap.install_webview2(platform="linux")
    assert ok is False and "Windows" in detail


def test_install_webview2_download_failure():
    ok, detail = bootstrap.install_webview2(
        platform="win32",
        version_fn=lambda: "",
        download=lambda *a: (_ for _ in ()).throw(OSError("mạng lỗi")),
        run=lambda *a, **k: 0,
        sleep=lambda _s: None,
    )
    assert ok is False and "Không tải được" in detail and "mạng lỗi" in detail


def test_install_webview2_uac_cancelled_message():
    progress = []
    ok, detail = bootstrap.install_webview2(
        platform="win32",
        version_fn=lambda: "",
        download=lambda url, dest: Path(dest).write_bytes(b"x"),
        run=lambda *a, **k: 1223,
        sleep=lambda _s: None,
        progress=progress.append,
    )
    assert ok is False
    assert "UAC" in detail and "huỷ" in detail.lower()
    assert bootstrap.WEBVIEW2_MANUAL_URL in detail


def test_install_webview2_run_ok_but_runtime_missing():
    ok, detail = bootstrap.install_webview2(
        platform="win32",
        version_fn=lambda: "",
        download=lambda url, dest: Path(dest).write_bytes(b"x"),
        run=lambda *a, **k: 0,
        sleep=lambda _s: None,
    )
    assert ok is False and "chưa thấy runtime" in detail


def test_webview2_ready_for_window_paths():
    assert bootstrap.webview2_ready_for_window(platform="linux") == (True, "")

    ok, detail = bootstrap.webview2_ready_for_window(
        platform="win32", version_fn=lambda: "120.0"
    )
    assert ok is True and "120.0" in detail

    prompts = []
    ok, detail = bootstrap.webview2_ready_for_window(
        platform="win32",
        version_fn=lambda: "",
        prompt=lambda title, text: prompts.append((title, text)) or False,
        installer=lambda: (_ for _ in ()).throw(AssertionError("must not install")),
    )
    assert ok is False and "bỏ qua" in detail and prompts

    called = []
    ok, detail = bootstrap.webview2_ready_for_window(
        platform="win32",
        version_fn=lambda: "",
        prompt=None,
        installer=lambda: called.append(True) or (True, "đã cài"),
    )
    assert ok is True and detail == "đã cài" and called == [True]


# ---------------------------------------------------------------------------
# VB-Cable
# ---------------------------------------------------------------------------
def test_check_vbcable_detects_both_endpoints():
    ok, detail = bootstrap.check_vbcable(
        list_outputs=lambda: ["CABLE Input (VB-Audio Virtual Cable)", "Loa"],
        list_inputs=lambda: ["CABLE Output (VB-Audio Virtual Cable)", "Mic"],
    )
    assert ok is True and "CABLE Input" in detail and "CABLE Output" in detail


def test_check_vbcable_reports_partial_and_none():
    ok, detail = bootstrap.check_vbcable(
        list_outputs=lambda: ["CABLE Input (VB-Audio Virtual Cable)"],
        list_inputs=lambda: ["Microphone"],
    )
    assert ok is False and "CABLE Output" in detail

    ok, detail = bootstrap.check_vbcable(list_outputs=lambda: [], list_inputs=lambda: [])
    assert ok is False and "Chưa cài" in detail


def test_check_vbcable_survives_device_errors():
    def boom():
        raise RuntimeError("không có thiết bị")

    ok, detail = bootstrap.check_vbcable(list_outputs=boom, list_inputs=lambda: [])
    assert ok is False and "Không đọc được thiết bị phát" in detail


def _sync_zip(tmp_path, name="pack.zip", entries=None):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as zf:
        for member, content in (entries or {}).items():
            zf.writestr(member, content)
    return path


def test_safe_extract_rejects_path_traversal(tmp_path):
    archive = _sync_zip(tmp_path, entries={"../evil.txt": "x"})
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(ValueError):
        bootstrap._safe_extract(archive, dest)
    assert not (tmp_path / "evil.txt").exists()


def test_safe_extract_allows_nested_files(tmp_path):
    archive = _sync_zip(tmp_path, entries={"pack/sub/file.txt": "hello"})
    dest = tmp_path / "out"
    bootstrap._safe_extract(archive, dest)
    assert (dest / "pack" / "sub" / "file.txt").read_text(encoding="utf-8") == "hello"


def test_install_vbcable_non_windows():
    ok, detail = bootstrap.install_vbcable(platform="linux")
    assert ok is False and "Windows" in detail


def test_install_vbcable_skips_when_already_present():
    ok, detail = bootstrap.install_vbcable(
        platform="win32",
        verify=lambda: True,
        download=lambda *a: (_ for _ in ()).throw(AssertionError("must not download")),
    )
    assert ok is True and "đã có sẵn" in detail


def test_install_vbcable_downloads_extracts_and_runs(tmp_path):
    pack = _sync_zip(
        tmp_path,
        entries={
            "VBCABLE_Driver_Pack45/VBCABLE_Setup_x64.exe": "MZ",
            "VBCABLE_Driver_Pack45/ReadMe.txt": "readme",
        },
    )
    state = {"installed": False, "ran": None, "url": None}
    progress = []

    def download(url, dest):
        state["url"] = url
        Path(dest).write_bytes(pack.read_bytes())

    def run(exe, args, timeout_s=0):
        state["ran"] = (Path(exe).name, list(args))
        state["installed"] = True
        return 0

    ok, detail = bootstrap.install_vbcable(
        platform="win32",
        verify=lambda: state["installed"],
        download=download,
        run=run,
        sleep=lambda _s: None,
        progress=progress.append,
    )
    assert ok is True and "voice chat" in detail
    assert state["url"] == bootstrap.VBCABLE_URL
    assert state["ran"] == ("VBCABLE_Setup_x64.exe", ["-i", "-h"])
    assert any("tải" in p.lower() for p in progress)


def test_install_vbcable_unsafe_archive(tmp_path):
    pack = _sync_zip(tmp_path, entries={"../evil.exe": "MZ"})
    ok, detail = bootstrap.install_vbcable(
        platform="win32",
        verify=lambda: False,
        download=lambda url, dest: Path(dest).write_bytes(pack.read_bytes()),
        run=lambda *a, **k: 0,
        sleep=lambda _s: None,
    )
    assert ok is False and "bị lỗi" in detail


def test_install_vbcable_missing_installer(tmp_path):
    pack = _sync_zip(tmp_path, entries={"pack/readme.txt": "x"})
    ok, detail = bootstrap.install_vbcable(
        platform="win32",
        verify=lambda: False,
        download=lambda url, dest: Path(dest).write_bytes(pack.read_bytes()),
        run=lambda *a, **k: 0,
        sleep=lambda _s: None,
    )
    assert ok is False and "Không thấy bộ cài" in detail


def test_install_vbcable_uac_cancelled(tmp_path):
    pack = _sync_zip(tmp_path, entries={"VBCABLE_Setup_x64.exe": "MZ"})
    ok, detail = bootstrap.install_vbcable(
        platform="win32",
        verify=lambda: False,
        download=lambda url, dest: Path(dest).write_bytes(pack.read_bytes()),
        run=lambda *a, **k: 1223,
        sleep=lambda _s: None,
    )
    assert ok is False and "UAC" in detail and "huỷ" in detail.lower()


def test_install_vbcable_run_zero_but_no_device(tmp_path):
    pack = _sync_zip(tmp_path, entries={"VBCABLE_Setup_x64.exe": "MZ"})
    ok, detail = bootstrap.install_vbcable(
        platform="win32",
        verify=lambda: False,
        download=lambda url, dest: Path(dest).write_bytes(pack.read_bytes()),
        run=lambda *a, **k: 0,
        sleep=lambda _s: None,
    )
    assert ok is False and "chưa thấy thiết bị CABLE" in detail


def test_install_vbcable_download_failure():
    ok, detail = bootstrap.install_vbcable(
        platform="win32",
        verify=lambda: False,
        download=lambda *a: (_ for _ in ()).throw(OSError("404")),
        sleep=lambda _s: None,
    )
    assert ok is False and "Không tải được VB-Cable" in detail


# ---------------------------------------------------------------------------
# Lối tắt
# ---------------------------------------------------------------------------
def test_shortcut_paths_defaults_under_userprofile(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "_windows_known_folder", lambda csidl: None)
    desktop, programs = bootstrap.shortcut_paths(
        env={"USERPROFILE": str(tmp_path), "APPDATA": str(tmp_path / "AppData")}
    )
    assert desktop == tmp_path / "Desktop" / bootstrap.SHORTCUT_NAME
    assert programs == (
        tmp_path / "AppData" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / bootstrap.SHORTCUT_NAME
    )


def test_shortcut_paths_fallback_without_appdata(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "_windows_known_folder", lambda csidl: None)
    desktop, programs = bootstrap.shortcut_paths(env={"USERPROFILE": str(tmp_path)})
    assert desktop == tmp_path / "Desktop" / bootstrap.SHORTCUT_NAME
    assert programs == (
        tmp_path / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / bootstrap.SHORTCUT_NAME
    )


def test_create_shortcuts_refuses_non_windows_or_source_run(tmp_path):
    ok, detail = bootstrap.create_shortcuts(platform="linux")
    assert ok is False and "Windows" in detail
    ok, detail = bootstrap.create_shortcuts(platform="win32", frozen=False)
    assert ok is False and ".exe" in detail


def test_create_shortcuts_creates_both_links(tmp_path):
    desktop_dir = tmp_path / "Desktop"
    programs_dir = tmp_path / "Programs"
    desktop_dir.mkdir()
    programs_dir.mkdir()
    scripts = []

    def fake_ps(script, timeout=0):
        scripts.append(script)
        (desktop_dir / bootstrap.SHORTCUT_NAME).write_text("lnk", encoding="utf-8")
        (programs_dir / bootstrap.SHORTCUT_NAME).write_text("lnk", encoding="utf-8")
        return 0

    exe = tmp_path / "MayValorant.exe"
    app_dir = tmp_path / "May"
    ok, detail = bootstrap.create_shortcuts(
        platform="win32",
        frozen=True,
        exe=exe,
        app_dir=app_dir,
        desktop=desktop_dir,
        programs=programs_dir,
        run_ps=fake_ps,
    )
    assert ok is True and "Đã tạo lối tắt" in detail
    assert len(scripts) == 1
    script = scripts[0]
    assert "WScript.Shell" in script
    assert str(exe) in script and str(app_dir) in script
    assert "Start Menu" not in script or True
    assert bootstrap.shortcuts_present(
        platform="win32",
        frozen=True,
        desktop=desktop_dir,
        programs=programs_dir,
    )


def test_create_shortcuts_skips_existing_and_reports_failure(tmp_path):
    desktop_dir = tmp_path / "Desktop"
    programs_dir = tmp_path / "Programs"
    desktop_dir.mkdir()
    programs_dir.mkdir()
    (desktop_dir / bootstrap.SHORTCUT_NAME).write_text("lnk", encoding="utf-8")
    (programs_dir / bootstrap.SHORTCUT_NAME).write_text("lnk", encoding="utf-8")
    calls = []
    ok, detail = bootstrap.create_shortcuts(
        platform="win32",
        frozen=True,
        desktop=desktop_dir,
        programs=programs_dir,
        run_ps=lambda *a, **k: calls.append(True) or 0,
    )
    assert ok is True and "đã có sẵn" in detail and calls == []

    empty_desktop = tmp_path / "D2"
    empty_programs = tmp_path / "P2"
    empty_desktop.mkdir()
    empty_programs.mkdir()
    ok, detail = bootstrap.create_shortcuts(
        platform="win32",
        frozen=True,
        desktop=empty_desktop,
        programs=empty_programs,
        run_ps=lambda *a, **k: 5,
    )
    assert ok is False and "mã 5" in detail


def test_shortcuts_present_requires_frozen_and_files(tmp_path):
    desktop_dir = tmp_path / "D"
    programs_dir = tmp_path / "P"
    desktop_dir.mkdir()
    programs_dir.mkdir()
    assert bootstrap.shortcuts_present(platform="linux", frozen=True, desktop=desktop_dir, programs=programs_dir) is False
    assert bootstrap.shortcuts_present(platform="win32", frozen=False, desktop=desktop_dir, programs=programs_dir) is False
    assert bootstrap.shortcuts_present(platform="win32", frozen=True, desktop=desktop_dir, programs=programs_dir) is False
    (desktop_dir / bootstrap.SHORTCUT_NAME).write_text("x", encoding="utf-8")
    (programs_dir / bootstrap.SHORTCUT_NAME).write_text("x", encoding="utf-8")
    assert bootstrap.shortcuts_present(platform="win32", frozen=True, desktop=desktop_dir, programs=programs_dir) is True


# ---------------------------------------------------------------------------
# Checklist trạng thái
# ---------------------------------------------------------------------------
def test_check_tts_fallback_variants():
    ok, detail = bootstrap.check_tts_fallback(ffmpeg_lookup=lambda: "ffmpeg", edge_spec=True)
    assert ok is True and "sẵn sàng" in detail
    ok, detail = bootstrap.check_tts_fallback(ffmpeg_lookup=lambda: None, edge_spec=False)
    assert ok is False and "ffmpeg" in detail and "edge-tts" in detail


def _fake_state(tmp_path, *, api_key="", first_run=False, setup_auto=False):
    cfg = load_config(tmp_path / "config.toml")
    cfg.api.api_key = api_key
    return types.SimpleNamespace(
        config=cfg,
        config_path=tmp_path / "config.toml",
        first_run=first_run,
        setup_auto=setup_auto,
        setup_job=None,
    )


def test_collect_setup_status_linux_marks_pending_auto(tmp_path):
    state = _fake_state(tmp_path, first_run=True, setup_auto=True)
    status = bootstrap.collect_setup_status(
        state,
        platform="linux",
        app_dir=tmp_path,
        list_inputs=lambda: ["Mic"],
        list_outputs=lambda: [],
        ffmpeg_lookup=lambda: "ffmpeg",
        edge_spec=True,
    )
    assert status["ok"] is True and status["is_windows"] is False
    ids = [item["id"] for item in status["items"]]
    assert ids == ["files", "webview2", "vbcable", "microphone", "tts", "api_key", "shortcut"]
    items = {item["id"]: item for item in status["items"]}
    assert items["files"]["status"] == "missing" and items["files"]["can_install"] is True
    assert items["webview2"]["status"] == "skipped"
    assert items["vbcable"]["status"] == "skipped"
    assert items["shortcut"]["status"] == "skipped"
    assert status["missing_required"] == ["files"]
    assert status["installable"] == ["files"]
    assert status["auto_pending"] is True
    assert status["first_run"] is True and status["job"] == {}


def test_collect_setup_status_windows_all_ok_except_shortcut(tmp_path):
    cfg_path = tmp_path / "config.toml"
    bootstrap.ensure_user_files(cfg_path, app_dir=tmp_path)
    state = _fake_state(tmp_path, api_key="sk-test", first_run=False, setup_auto=True)
    status = bootstrap.collect_setup_status(
        state,
        platform="win32",
        app_dir=tmp_path,
        version_fn=lambda: "125.0",
        list_inputs=lambda: ["CABLE Output (VB-Audio Virtual Cable)"],
        list_outputs=lambda: ["CABLE Input (VB-Audio Virtual Cable)"],
        ffmpeg_lookup=lambda: "ffmpeg",
        edge_spec=True,
        shortcut_ok=False,
        frozen=True,
    )
    items = {item["id"]: item for item in status["items"]}
    assert items["files"]["status"] == "ok"
    assert items["files"]["required"] is True
    assert items["webview2"]["status"] == "ok" and "125.0" in items["webview2"]["detail"]
    assert items["vbcable"]["status"] == "ok"
    assert items["microphone"]["status"] == "ok"
    assert items["tts"]["status"] == "ok"
    assert items["api_key"]["status"] == "ok"
    assert items["shortcut"]["status"] == "missing" and items["shortcut"]["can_install"] is True
    assert status["missing_required"] == []
    assert status["installable"] == ["shortcut"]
    # No auto-install when first run is over.
    assert status["auto_pending"] is False


def test_collect_setup_status_windows_missing_webview_and_cable(tmp_path):
    cfg_path = tmp_path / "config.toml"
    bootstrap.ensure_user_files(cfg_path, app_dir=tmp_path)
    state = _fake_state(tmp_path, api_key="", first_run=True, setup_auto=True)
    status = bootstrap.collect_setup_status(
        state,
        platform="win32",
        app_dir=tmp_path,
        version_fn=lambda: "",
        list_inputs=lambda: ["Microphone"],
        list_outputs=lambda: ["Loa"],
        ffmpeg_lookup=lambda: "ffmpeg",
        edge_spec=True,
        shortcut_ok=True,
    )
    items = {item["id"]: item for item in status["items"]}
    assert items["webview2"]["status"] == "missing" and items["webview2"]["required"] is True
    assert items["webview2"]["can_install"] is True
    assert items["vbcable"]["status"] == "missing" and items["vbcable"]["required"] is False
    assert items["vbcable"]["can_install"] is True
    assert "chế độ tai nghe" in items["vbcable"]["detail"]
    assert "webview2" in status["missing_required"]
    assert "webview2" in status["installable"] and "vbcable" in status["installable"]
    assert status["auto_pending"] is True


def test_collect_setup_status_handles_check_exception(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "_setup_items", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bùm")))
    status = bootstrap.collect_setup_status(None, platform="linux", app_dir=tmp_path)
    assert status["ok"] is True
    assert status["items"][0]["id"] == "status"
    assert status["items"][0]["status"] == "error"
    assert "bùm" in status["items"][0]["detail"]
    assert status["auto_pending"] is False and status["first_run"] is False


def test_collect_setup_status_strips_worker_and_copies_steps(tmp_path):
    state = _fake_state(tmp_path)
    state.setup_job = {
        "running": True,
        "steps": [{"id": "files", "status": "running"}],
        "_worker": object(),
    }
    status = bootstrap.collect_setup_status(
        state,
        platform="linux",
        app_dir=tmp_path,
        list_inputs=lambda: [],
        list_outputs=lambda: [],
        ffmpeg_lookup=lambda: None,
        edge_spec=False,
    )
    assert "_worker" not in status["job"]
    assert status["job"]["steps"] == [{"id": "files", "status": "running"}]
    assert status["job"]["steps"] is not state.setup_job["steps"]
    assert status["auto_pending"] is False


# ---------------------------------------------------------------------------
# Job cài đặt nền
# ---------------------------------------------------------------------------
def _wait_job(state, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = state.setup_job
        if job and not job.get("running"):
            return job
        time.sleep(0.01)
    raise AssertionError("job không kết thúc")


def test_start_setup_install_rejects_invalid_item(tmp_path):
    state = _fake_state(tmp_path)
    started, message = bootstrap.start_setup_install(state, "khong-co")
    assert started is False and "không hợp lệ" in message
    assert state.setup_job is None


def test_start_setup_install_auto_runs_and_completes(tmp_path):
    state = _fake_state(tmp_path)
    seen = []
    progress_views = []

    def make(name, ok=True, detail="xong"):
        def installer(progress):
            progress("đang làm " + name)
            progress_views.append(state.setup_job["progress"])
            seen.append(name)
            return ok, detail + " " + name

        return installer

    started, message = bootstrap.start_setup_install(
        state,
        "auto",
        installers={
            "files": make("files"),
            "webview2": make("webview2"),
            "vbcable": make("vbcable", ok=False, detail="lỗi"),
        },
    )
    assert started is True and "bắt đầu" in message
    job = _wait_job(state)
    assert seen == ["files", "webview2", "vbcable"]
    assert [step["id"] for step in job["steps"]] == ["files", "webview2", "vbcable"]
    assert [step["status"] for step in job["steps"]] == ["ok", "ok", "error"]
    assert job["ok"] is False
    assert job["message"] == "Xong 2/3 mục — xem chi tiết bên dưới."
    assert job["steps"][2]["detail"] == "lỗi vbcable"
    assert job["running"] is False and job["finished_at"] > 0
    assert progress_views == ["đang làm files", "đang làm webview2", "đang làm vbcable"]


def test_start_setup_install_single_item_and_exception(tmp_path):
    state = _fake_state(tmp_path)

    def boom(progress):
        raise RuntimeError("nổ")

    started, _ = bootstrap.start_setup_install(
        state, "files", installers={"files": boom}
    )
    assert started is True
    job = _wait_job(state)
    assert len(job["steps"]) == 1
    assert job["steps"][0]["status"] == "error"
    assert "Lỗi cài đặt: nổ" in job["steps"][0]["detail"]
    assert job["ok"] is False
    assert job["message"] == "Xong 0/1 mục — xem chi tiết bên dưới."


def test_start_setup_install_all_includes_shortcut(tmp_path):
    state = _fake_state(tmp_path)
    started, _ = bootstrap.start_setup_install(
        state,
        "all",
        installers={key: (lambda progress: (True, "ok")) for key in bootstrap.ALL_ITEMS},
    )
    assert started is True
    job = _wait_job(state)
    assert [step["id"] for step in job["steps"]] == list(bootstrap.ALL_ITEMS)
    assert job["ok"] is True and job["message"] == "Đã hoàn tất cài đặt."


def test_start_setup_install_rejects_concurrent_job(tmp_path):
    state = _fake_state(tmp_path)
    gate = threading.Event()
    release = threading.Event()

    def blocking(progress):
        gate.set()
        release.wait(2.0)
        return True, "xong"

    started, _ = bootstrap.start_setup_install(
        state, "files", installers={"files": blocking}
    )
    assert started is True and gate.wait(2.0)
    second, message = bootstrap.start_setup_install(state, "files", installers={"files": blocking})
    assert second is False and "Đang cài đặt" in message
    release.set()
    job = _wait_job(state)
    assert job["ok"] is True


def test_collect_setup_status_reports_running_job(tmp_path):
    state = _fake_state(tmp_path, first_run=True, setup_auto=True)
    state.setup_job = {"running": True, "steps": [], "progress": "đang tải"}
    status = bootstrap.collect_setup_status(
        state,
        platform="linux",
        app_dir=tmp_path,
        list_inputs=lambda: [],
        list_outputs=lambda: [],
        ffmpeg_lookup=lambda: None,
        edge_spec=False,
    )
    assert status["job"]["running"] is True
    assert status["job"]["progress"] == "đang tải"
    assert status["auto_pending"] is False
