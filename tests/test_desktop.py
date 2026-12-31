"""Cửa sổ ứng dụng pywebview: tạo cửa sổ, storage, icon, fallback trình duyệt."""

import os
import sys
import types

from vat import desktop


class _Signal:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class _Events:
    def __init__(self):
        self.loaded = _Signal()


class _Window:
    def __init__(self):
        self.events = _Events()


class _FakeWebview:
    __version__ = "6.2.1"

    def __init__(self, *, fail_create=False, fail_start=False, run_runner=True, raise_in_runner=False):
        self.created = []
        self.started = []
        self.window = _Window()
        self.fail_create = fail_create
        self.fail_start = fail_start
        self.run_runner = run_runner
        self.raise_in_runner = raise_in_runner

    def create_window(self, *args, **kwargs):
        if self.fail_create:
            raise RuntimeError("không tạo được cửa sổ")
        self.created.append((args, kwargs))
        return self.window

    def start(self, func, **kwargs):
        self.started.append((func, kwargs))
        if self.run_runner:
            func()
            if self.fail_start:
                raise RuntimeError("start xong runner rồi lỗi")
        elif self.fail_start:
            raise RuntimeError("start lỗi trước runner")


def test_is_windows():
    assert desktop.is_windows("win32") is True
    assert desktop.is_windows("win-amd64") is True
    assert desktop.is_windows("linux") is False
    assert desktop.is_windows("darwin") is False


def test_webview_module_none_when_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)
    assert desktop.webview_module() is None
    assert desktop.webview_available() is False


def test_webview_module_returns_module(monkeypatch):
    fake = types.SimpleNamespace(__version__="6.2.1")
    monkeypatch.setitem(sys.modules, "webview", fake)
    assert desktop.webview_module() is fake
    assert desktop.webview_available() is True


def test_storage_path_prefers_app_dir(tmp_path):
    path = desktop.storage_path(tmp_path)
    assert path == str(tmp_path / "webview_data")
    assert (tmp_path / "webview_data").is_dir()


def test_storage_path_falls_back_when_app_dir_unwritable(monkeypatch, tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    local = tmp_path / "localappdata"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    path = desktop.storage_path(blocker)
    assert path == str(local / "MayValorant" / "webview_data")
    assert (local / "MayValorant" / "webview_data").is_dir()


def test_icon_path_source_tree_exists():
    path = desktop.icon_path()
    assert path.endswith("may.ico")
    assert os.path.isfile(path)


def test_icon_path_prefers_bundle(monkeypatch, tmp_path):
    asset = tmp_path / "assets" / "may.ico"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"ico")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert desktop.icon_path() == str(asset)


def test_prepare_window_non_windows_is_noop():
    assert desktop.prepare_window(platform="linux") == (True, "")


def test_prepare_window_windows_calls_installer_when_missing():
    calls = []

    def installer():
        calls.append(True)
        return True, "đã cài"

    ok, detail = desktop.prepare_window(
        platform="win32", version_fn=lambda: "", installer=installer
    )
    assert (ok, detail) == (True, "đã cài")
    assert calls == [True]


def test_prepare_window_windows_skips_when_present():
    def installer():
        raise AssertionError("must not install when present")

    ok, detail = desktop.prepare_window(
        platform="win32", version_fn=lambda: "130.0", installer=installer
    )
    assert ok is True and "130.0" in detail


def test_app_window_without_webview_returns_false(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)
    assert desktop.app_window("http://127.0.0.1:1/") is False


def test_app_window_creates_window_and_starts_with_expected_kwargs(tmp_path):
    fake = _FakeWebview()
    events = {"start": 0, "loaded": 0}

    def on_start():
        events["start"] += 1

    def on_loaded():
        events["loaded"] += 1

    result = desktop.app_window(
        "http://127.0.0.1:8765/#token=abc",
        on_start=on_start,
        on_loaded=on_loaded,
        platform="win32",
        webview_mod=fake,
        storage=str(tmp_path / "wv"),
        debug=False,
    )

    assert result is True
    assert len(fake.created) == 1
    args, kwargs = fake.created[0]
    assert args[0] == desktop.WINDOW_TITLE
    assert args[1] == "http://127.0.0.1:8765/#token=abc"
    assert kwargs["min_size"] == (960, 640)
    assert kwargs["resizable"] is True
    assert kwargs["background_color"] == desktop.WINDOW_BG
    assert kwargs["text_select"] is True
    assert kwargs["confirm_close"] is False

    assert len(fake.started) == 1
    _func, start_kwargs = fake.started[0]
    assert start_kwargs["private_mode"] is False
    assert start_kwargs["debug"] is False
    assert start_kwargs["gui"] == "edgechromium"
    assert start_kwargs["storage_path"] == str(tmp_path / "wv")
    assert "icon" not in start_kwargs or start_kwargs["icon"].endswith("may.ico")
    assert events["start"] == 1

    assert len(fake.window.events.loaded.handlers) == 1
    fake.window.events.loaded.handlers[0]()
    assert events["loaded"] == 1


def test_app_window_non_windows_omits_edgechromium_gui():
    fake = _FakeWebview()
    assert desktop.app_window("http://127.0.0.1:1/", platform="linux", webview_mod=fake) is True
    _func, start_kwargs = fake.started[0]
    assert "gui" not in start_kwargs
    assert "icon" not in start_kwargs
    assert start_kwargs["private_mode"] is False


def test_app_window_minimal_window_without_events_or_storage():
    class MinimalWebview:
        def __init__(self):
            self.start_kwargs = {}

        def create_window(self, *a, **k):
            return object()

        def start(self, func, **kwargs):
            self.start_kwargs = kwargs
            func()

    fake = MinimalWebview()
    assert desktop.app_window("http://x/", platform="win32", webview_mod=fake) is True
    assert "storage_path" not in fake.start_kwargs


def test_app_window_returns_false_when_create_fails():
    fake = _FakeWebview(fail_create=True)
    assert desktop.app_window("http://x/", platform="win32", webview_mod=fake) is False
    assert fake.started == []


def test_app_window_returns_false_when_start_fails_before_runner():
    fake = _FakeWebview(fail_start=True, run_runner=False)
    assert desktop.app_window("http://x/", platform="win32", webview_mod=fake) is False


def test_app_window_returns_true_when_start_fails_after_runner_started():
    fake = _FakeWebview(fail_start=True, run_runner=True)
    called = []
    assert (
        desktop.app_window("http://x/", on_start=lambda: called.append(True), platform="win32", webview_mod=fake)
        is True
    )
    assert called == [True]


def test_app_window_swallows_on_start_and_on_loaded_errors():
    fake = _FakeWebview()

    def boom():
        raise RuntimeError("lỗi thread nền")

    assert (
        desktop.app_window(
            "http://x/", on_start=boom, on_loaded=boom, platform="win32", webview_mod=fake
        )
        is True
    )
    fake.window.events.loaded.handlers[0]()


def test_open_in_browser_uses_webbrowser(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop.webbrowser, "open", lambda url, new=0: calls.append((url, new)) or True)
    assert desktop.open_in_browser("http://127.0.0.1:1/#token=t") is True
    assert calls == [("http://127.0.0.1:1/#token=t", 2)]


def test_open_in_browser_returns_false_when_all_fail(monkeypatch):
    monkeypatch.setattr(desktop.webbrowser, "open", lambda *a, **k: False)
    monkeypatch.setattr(desktop, "is_windows", lambda platform=None: False)
    assert desktop.open_in_browser("http://x/") is False


def test_open_in_browser_windows_startfile_fallback(monkeypatch):
    opened = []
    monkeypatch.setattr(desktop.webbrowser, "open", lambda *a, **k: False)
    monkeypatch.setattr(desktop, "is_windows", lambda platform=None: True)
    monkeypatch.setattr(os, "startfile", lambda url: opened.append(url), raising=False)
    assert desktop.open_in_browser("http://x/") is True
    assert opened == ["http://x/"]
