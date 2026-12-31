"""Cửa sổ ứng dụng gốc (pywebview + WebView2), không cần mở trình duyệt.

Dashboard/API vẫn chạy trong tiến trình (uvicorn nội bộ, chỉ 127.0.0.1) nhưng
người dùng chỉ thấy một cửa sổ app duy nhất. Nếu thiếu pywebview/WebView2 hoặc
khởi tạo lỗi, ``main`` tự lùi về mở trình duyệt mặc định để app không chết.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import webbrowser
from pathlib import Path

log = logging.getLogger("vat.desktop")

WINDOW_TITLE = "May — Valorant"
WINDOW_BG = "#0b0e14"


def is_windows(platform: str | None = None) -> bool:
    return (platform or sys.platform).startswith("win")


def webview_module():
    try:
        import webview  # type: ignore[import-not-found]

        return webview
    except Exception:  # noqa: BLE001 - optional/broken runtime -> browser fallback
        return None


def webview_available() -> bool:
    return webview_module() is not None


def icon_path() -> str:
    """Đường dẫn may.ico (bundle PyInstaller hoặc thư mục assets khi chạy mã nguồn)."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "may.ico")
    try:
        from vat import paths

        if paths.is_frozen():
            candidates.append(paths.app_dir() / "assets" / "may.ico")
    except Exception:  # noqa: BLE001
        pass
    candidates.append(Path(__file__).resolve().parents[2] / "assets" / "may.ico")
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except Exception:  # noqa: BLE001
            continue
    return ""


def storage_path(app_dir: Path | str | None = None) -> str:
    """Thư mục lưu cookie/localStorage WebView2; ưu tiên cạnh app, fallback AppData."""
    candidates: list[Path] = []
    if app_dir is not None:
        candidates.append(Path(app_dir) / "webview_data")
    else:
        from vat import paths

        candidates.append(paths.app_dir() / "webview_data")
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    if local:
        candidates.append(Path(local) / "MayValorant" / "webview_data")
    candidates.append(Path.home() / ".local" / "share" / "MayValorant" / "webview_data")
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return str(candidate)
        except Exception:  # noqa: BLE001 - thử thư mục kế tiếp
            continue
    return ""


def prepare_window(
    *,
    prompt=None,
    version_fn=None,
    installer=None,
    platform: str | None = None,
) -> tuple[bool, str]:
    """Trên Windows: đảm bảo WebView2 Runtime có sẵn trước khi tạo cửa sổ."""
    if not is_windows(platform):
        return True, ""
    from vat import bootstrap

    return bootstrap.webview2_ready_for_window(
        prompt=prompt,
        version_fn=version_fn,
        installer=installer,
        platform=platform,
    )


def app_window(
    url: str,
    *,
    on_start=None,
    on_loaded=None,
    title: str = WINDOW_TITLE,
    width: int = 1320,
    height: int = 880,
    min_size: tuple[int, int] = (960, 640),
    platform: str | None = None,
    webview_mod=None,
    storage: str | None = None,
    debug: bool = False,
) -> bool:
    """Mở cửa sổ app và block tới khi đóng. False nếu không mở được cửa sổ gốc.

    ``on_start`` chạy trong thread riêng do pywebview gọi khi GUI đã khởi động
    (dùng để bật vòng lặp âm thanh); ``on_loaded`` chạy khi trang dashboard tải
    xong (dùng để đóng cửa sổ trắng nếu server nội bộ lỗi — tuỳ chọn).
    """
    windows = is_windows(platform)
    mod = webview_mod if webview_mod is not None else webview_module()
    if mod is None:
        return False
    try:
        window = mod.create_window(
            title,
            url,
            width=width,
            height=height,
            min_size=min_size,
            resizable=True,
            background_color=WINDOW_BG,
            text_select=True,
            confirm_close=False,
        )
    except Exception:  # noqa: BLE001 - caller falls back to browser
        log.exception("Không tạo được cửa sổ pywebview")
        return False

    events = getattr(window, "events", None)
    if on_loaded is not None and events is not None and hasattr(events, "loaded"):
        def _loaded() -> None:
            try:
                on_loaded()
            except Exception:  # noqa: BLE001
                log.exception("on_loaded lỗi")

        try:
            events.loaded += _loaded
        except Exception:  # noqa: BLE001 - event API khác bản pywebview
            log.debug("Không gắn được sự kiện loaded")

    start_kwargs: dict = {"private_mode": False, "debug": bool(debug)}
    if windows:
        start_kwargs["gui"] = "edgechromium"
        icon = icon_path()
        if icon:
            start_kwargs["icon"] = icon
    if storage:
        start_kwargs["storage_path"] = storage

    started = threading.Event()

    def _runner() -> None:
        started.set()
        if on_start is not None:
            try:
                on_start()
            except Exception:  # noqa: BLE001 - không để thread nền chết im lặng
                log.exception("on_start lỗi")

    try:
        mod.start(_runner, **start_kwargs)
    except Exception:  # noqa: BLE001
        log.exception("Không mở được cửa sổ ứng dụng")
        # Nếu _runner đã chạy thì audio đã bật; đừng lùi về browser rồi chạy trùng.
        return started.is_set()
    return True


def open_in_browser(url: str) -> bool:
    """Mở dashboard bằng trình duyệt mặc định (chỉ dùng khi không có cửa sổ gốc)."""
    try:
        if webbrowser.open(url, new=2):
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        if is_windows():
            os.startfile(url)  # type: ignore[attr-defined]
            return True
    except Exception:  # noqa: BLE001
        pass
    return False
