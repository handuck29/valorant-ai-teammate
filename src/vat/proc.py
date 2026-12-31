"""Tiện ích tiến trình con: ẩn cửa sổ CMD trên Windows.

Bản .exe chạy không có console (``--windowed``); nếu tiến trình con (watchdog,
ffmpeg, PC Agent, app mở hộ) bật cửa sổ console thì người dùng sẽ thấy các bảng
đen nhấp nháy. Mọi chỗ gọi ``subprocess`` đều truyền ``**hidden_process_kwargs()``.
"""

from __future__ import annotations

import subprocess
import sys

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000


def hidden_process_kwargs() -> dict:
    """Kwargs cho ``subprocess`` để không hiện cửa sổ console trên Windows."""
    if not IS_WINDOWS:
        return {}
    kwargs: dict = {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW)
    }
    startupinfo_cls = getattr(subprocess, "STARTUPINFO", None)
    if startupinfo_cls is not None:
        info = startupinfo_cls()
        info.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        info.wShowWindow = 0  # SW_HIDE
        kwargs["startupinfo"] = info
    return kwargs
