"""Dashboard setup API + token LAN + desktop flags (v0.7.0)."""

import time
from pathlib import Path

from starlette.testclient import TestClient

import vat.__main__ as main_mod
from vat import bootstrap, paths
from vat.config import GateConfig, MayConfig, load_config
from vat.pipeline.gate import Gate
from vat.pipeline.session import CostMeter, Session
from vat.ui.server import AppState, _config_to_public, create_app


def _state(tmp_path, *, allow_lan=False, token="tok", first_run=False, setup_auto=False):
    cfg = load_config(tmp_path / "c.toml")
    cfg.ui.allow_lan = allow_lan
    cfg.ui.token = token
    return AppState(
        config=cfg,
        session=Session(GateConfig()),
        gate=Gate(MayConfig()),
        transcript=[],
        cost=CostMeter(),
        config_path=tmp_path / "c.toml",
        first_run=first_run,
        setup_auto=setup_auto,
    )


def _client(tmp_path, **kwargs):
    state = _state(tmp_path, **kwargs)
    return TestClient(create_app(state)), state


def _wait_job(state, timeout=4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = state.setup_job
        if job and not job.get("running"):
            return job
        time.sleep(0.02)
    raise AssertionError("setup job không chạy xong")


def test_setup_status_shape(tmp_path):
    client, state = _client(tmp_path, first_run=True, setup_auto=True)
    r = client.get("/api/setup/status")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["first_run"] is True
    assert body["platform"]
    assert isinstance(body["items"], list) and body["items"]
    ids = [item["id"] for item in body["items"]]
    assert ids == ["files", "webview2", "vbcable", "microphone", "tts", "api_key", "shortcut"]
    for key in ("missing_required", "installable", "job", "auto_pending", "is_windows", "app_dir"):
        assert key in body


def test_get_setup_status_never_installs_or_writes(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path)
    client, state = _client(tmp_path, first_run=True, setup_auto=True)
    body = client.get("/api/setup/status").json()
    assert body["auto_pending"] is True
    assert state.setup_job is None
    assert not (tmp_path / "c.toml").exists()
    assert not (tmp_path / "persona.md").exists()


def test_post_setup_install_rejects_invalid_item(tmp_path):
    client, state = _client(tmp_path)
    r = client.post("/api/setup/install", json={"item": "khong-hop-le"})
    assert r.status_code == 400
    body = r.json()
    assert body["ok"] is False
    assert "không hợp lệ" in body["error"]
    assert state.setup_job is None


def test_post_setup_install_runs_files_job(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path)
    client, state = _client(tmp_path, first_run=True, setup_auto=True)
    r = client.post("/api/setup/install", json={"item": "files"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "bắt đầu" in body["message"]
    assert [step["id"] for step in body["job"]["steps"]] == ["files"]

    job = _wait_job(state)
    assert job["ok"] is True
    assert job["steps"][0]["status"] == "ok"
    assert (tmp_path / "c.toml").exists()
    assert (tmp_path / "persona.md").exists()

    status = client.get("/api/setup/status").json()
    assert status["job"]["running"] is False
    assert status["auto_pending"] is False
    files_item = next(i for i in status["items"] if i["id"] == "files")
    assert files_item["status"] == "ok"


def test_post_setup_install_returns_409_when_job_running(tmp_path):
    client, state = _client(tmp_path)
    state.setup_job = {"running": True, "steps": [], "progress": "đang cài"}
    r = client.post("/api/setup/install", json={"item": "auto"})
    assert r.status_code == 409
    body = r.json()
    assert body["ok"] is False
    assert "Đang cài đặt" in body["message"]


def test_setup_routes_respect_lan_token(tmp_path):
    client, _state_obj = _client(tmp_path, allow_lan=True, token="tok")
    assert client.get("/api/setup/status").status_code == 200
    assert client.post("/api/setup/install", json={"item": "files"}).status_code == 401
    r = client.post(
        "/api/setup/install",
        json={"item": "khong-hop-le"},
        headers={"X-VAT-Token": "tok"},
    )
    assert r.status_code == 400


def test_config_public_masks_ui_token_and_api_key(tmp_path):
    state = _state(tmp_path, token="bi-mat-lan")
    state.config.api.api_key = "sk-bi-mat"
    data = _config_to_public(state.config)
    assert data["ui"]["token"] == ""
    assert data["ui"]["token_set"] is True
    assert data["api"]["api_key"] == ""
    assert data["api"]["api_key_set"] is True

    client = TestClient(create_app(state))
    body = client.get("/api/config").text
    assert "bi-mat-lan" not in body
    assert "sk-bi-mat" not in body


def test_saving_config_keeps_existing_token_blank_preserved(tmp_path):
    client, state = _client(tmp_path, token="tok-cu")
    cfg = client.get("/api/config").json()
    assert cfg["ui"]["token"] == ""
    cfg["ui"]["token"] = ""  # blank from UI must not clear the stored token
    cfg["may"]["nickname"] = "Bin"
    r = client.post("/api/config", json=cfg)
    assert r.status_code == 200
    assert state.config.ui.token == "tok-cu"
    assert state.config.may.nickname == "Bin"


# ---------------------------------------------------------------------------
# Entry-point helpers
# ---------------------------------------------------------------------------
def test_auto_setup_enabled_flags(monkeypatch):
    monkeypatch.delenv("MAY_NO_AUTO_SETUP", raising=False)
    assert main_mod._auto_setup_enabled(False) is True
    assert main_mod._auto_setup_enabled(True) is False
    for value in ("1", "true", "YES", "on"):
        monkeypatch.setenv("MAY_NO_AUTO_SETUP", value)
        assert main_mod._auto_setup_enabled(False) is False
    for value in ("", "0", "false", "off"):
        monkeypatch.setenv("MAY_NO_AUTO_SETUP", value)
        assert main_mod._auto_setup_enabled(False) is True


def test_prepare_user_files_respects_auto_setup(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path)
    cfg_path = tmp_path / "config.toml"

    assert main_mod._prepare_user_files(cfg_path, auto_setup=False) is False
    assert not cfg_path.exists()

    assert main_mod._prepare_user_files(cfg_path, auto_setup=True) is True
    assert cfg_path.exists() and (tmp_path / "persona.md").exists()

    assert main_mod._prepare_user_files(cfg_path, auto_setup=True) is False


def test_prepare_user_files_swallows_errors(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("đĩa lỗi")

    monkeypatch.setattr(bootstrap, "ensure_user_files", boom)
    assert main_mod._prepare_user_files(tmp_path / "c.toml", auto_setup=True) is False


def test_ensure_lan_token_generates_and_saves_only_when_needed(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.toml"
    cfg = load_config(cfg_path)
    cfg.ui.allow_lan = False
    cfg.ui.token = ""
    main_mod._ensure_lan_token(cfg, cfg_path)
    assert cfg.ui.token == ""

    cfg.ui.allow_lan = True
    main_mod._ensure_lan_token(cfg, cfg_path)
    assert len(cfg.ui.token) >= 16
    saved = load_config(cfg_path)
    assert saved.ui.token == cfg.ui.token

    existing = cfg.ui.token
    main_mod._ensure_lan_token(cfg, cfg_path)
    assert cfg.ui.token == existing


def test_port_helpers_and_url_for_user(tmp_path):
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    busy_port = sock.getsockname()[1]
    try:
        assert main_mod._port_is_free("127.0.0.1", busy_port) is False
        chosen = main_mod._choose_ui_port("127.0.0.1", busy_port)
        assert chosen != busy_port and 1 <= chosen <= 65535
    finally:
        sock.close()

    free = main_mod._choose_ui_port("127.0.0.1", 65534)
    assert 1 <= free <= 65535

    cfg = load_config(tmp_path / "c.toml")
    cfg.ui.allow_lan = False
    cfg.ui.token = "tok"
    assert main_mod._open_url_for_user("http://127.0.0.1:8000/", cfg) == "http://127.0.0.1:8000/"
    cfg.ui.allow_lan = True
    assert main_mod._open_url_for_user("http://127.0.0.1:8000/", cfg) == "http://127.0.0.1:8000/#token=tok"
    cfg.ui.token = ""
    assert main_mod._open_url_for_user("http://127.0.0.1:8000/", cfg) == "http://127.0.0.1:8000/"


def test_run_check_desktop_ok_and_missing(monkeypatch, capsys):
    import types

    monkeypatch.setattr(main_mod.sys, "platform", "linux")
    monkeypatch.setattr(
        "vat.desktop.webview_module",
        lambda: types.SimpleNamespace(__version__="6.2.1"),
    )
    monkeypatch.setattr("vat.desktop.storage_path", lambda: "/tmp/wv")
    assert main_mod._run_check_desktop() == 0
    out = capsys.readouterr().out
    assert "pywebview: OK (6.2.1)" in out
    assert "/tmp/wv" in out

    monkeypatch.setattr("vat.desktop.webview_module", lambda: None)
    assert main_mod._run_check_desktop() == 2
    err = capsys.readouterr().err
    assert "pywebview" in err


def test_run_audio_background_reports_errors_to_ui(monkeypatch, tmp_path):
    from vat.audio.devices import DeviceError
    from vat.providers.base import ProviderError

    state = _state(tmp_path)
    stop = main_mod.threading.Event()

    monkeypatch.setattr(
        main_mod, "_run_audio", lambda cfg, st, ev: (_ for _ in ()).throw(DeviceError("mất mic"))
    )
    main_mod._run_audio_background(state.config, state, stop)
    assert stop.is_set()
    assert state.last_error is not None and "Lỗi thiết bị âm thanh: mất mic" in state.last_error
    assert state.transcript[-1]["kind"] == "error"
    assert state.transcript[-1]["source"] == "audio"

    state2 = _state(tmp_path)
    stop2 = main_mod.threading.Event()
    monkeypatch.setattr(
        main_mod, "_run_audio", lambda cfg, st, ev: (_ for _ in ()).throw(ProviderError("hết key"))
    )
    main_mod._run_audio_background(state2.config, state2, stop2)
    assert stop2.is_set()
    assert "Lỗi API: hết key" in state2.last_error

    state3 = _state(tmp_path)
    stop3 = main_mod.threading.Event()
    monkeypatch.setattr(
        main_mod, "_run_audio", lambda cfg, st, ev: (_ for _ in ()).throw(RuntimeError("lỗi lạ"))
    )
    main_mod._run_audio_background(state3.config, state3, stop3)
    assert stop3.is_set()
    assert "Lỗi vòng lặp âm thanh: lỗi lạ" in state3.last_error


def test_run_desktop_app_falls_back_to_browser_when_webview_missing(monkeypatch, tmp_path):
    from vat import desktop

    state = _state(tmp_path)
    stop = main_mod.threading.Event()
    opened = []
    monkeypatch.setattr(desktop, "webview_available", lambda: False)
    monkeypatch.setattr(main_mod, "_run_browser_fallback", lambda cfg, st, url, ev: opened.append(url) or 7)

    result = main_mod._run_desktop_app(state.config, state, "http://127.0.0.1:9/", stop)
    assert result == 7 and opened == ["http://127.0.0.1:9/"]


def test_run_desktop_app_runs_audio_in_thread_and_stops_on_close(monkeypatch, tmp_path):
    from vat import desktop

    state = _state(tmp_path)
    stop = main_mod.threading.Event()
    started = []
    audio_calls = []

    def fake_audio(cfg, st, ev):
        audio_calls.append(True)
        ev.wait(2.0)

    monkeypatch.setattr(main_mod, "_run_audio", fake_audio)
    monkeypatch.setattr(desktop, "webview_available", lambda: True)
    monkeypatch.setattr(desktop, "prepare_window", lambda **kw: (True, "ok"))
    monkeypatch.setattr(desktop, "storage_path", lambda: "")

    def fake_app_window(url, *, on_start=None, storage=None):
        assert url == "http://127.0.0.1:9/"
        on_start()
        # Audio thread started in the background without blocking the window.
        deadline = time.monotonic() + 2
        while not audio_calls and time.monotonic() < deadline:
            time.sleep(0.01)
        assert audio_calls == [True]
        return True

    monkeypatch.setattr(desktop, "app_window", fake_app_window)
    result = main_mod._run_desktop_app(state.config, state, "http://127.0.0.1:9/", stop)
    assert result == 0
    assert stop.is_set()


def test_run_desktop_app_disables_webview_install_with_no_auto_setup(monkeypatch, tmp_path):
    from vat import desktop

    state = _state(tmp_path)
    stop = main_mod.threading.Event()
    captured = {}
    fallback = []

    monkeypatch.setattr(desktop, "webview_available", lambda: True)

    def fake_prepare(**kwargs):
        captured.update(kwargs)
        installer = kwargs["installer"]
        assert installer() == (False, "Tự cài đặt đang tắt (--no-auto-setup).")
        return False, "chưa có WebView2"

    monkeypatch.setattr(desktop, "prepare_window", fake_prepare)
    monkeypatch.setattr(main_mod, "_run_browser_fallback", lambda cfg, st, url, ev: fallback.append(url) or 0)

    assert main_mod._run_desktop_app(state.config, state, "http://127.0.0.1:9/", stop, auto_setup=False) == 0
    assert fallback == ["http://127.0.0.1:9/"]
    assert "installer" in captured and captured["platform"] == main_mod.sys.platform


def test_run_desktop_app_falls_back_when_app_window_fails(monkeypatch, tmp_path):
    from vat import desktop

    state = _state(tmp_path)
    stop = main_mod.threading.Event()
    fallback = []
    monkeypatch.setattr(desktop, "webview_available", lambda: True)
    monkeypatch.setattr(desktop, "prepare_window", lambda **kw: (True, "ok"))
    monkeypatch.setattr(desktop, "storage_path", lambda: "")
    monkeypatch.setattr(desktop, "app_window", lambda url, **kw: False)
    monkeypatch.setattr(main_mod, "_run_browser_fallback", lambda cfg, st, url, ev: fallback.append(url) or 3)

    assert main_mod._run_desktop_app(state.config, state, "http://127.0.0.1:9/", stop) == 3
    assert fallback == ["http://127.0.0.1:9/"]
    assert stop.is_set()
