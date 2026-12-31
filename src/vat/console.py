"""Stdio an toàn cho bản .exe không có console (PyInstaller ``--windowed``).

Khi đóng gói không console, ``sys.stdout``/``sys.stderr`` là ``None`` và mọi
``print()`` sẽ ném ``AttributeError``. Module này cấp lại luồng: ưu tiên bám vào
console cha (nếu người dùng chạy ``MayValorant.exe --check`` từ cmd/PowerShell),
nếu không có thì ghi vào ``logs/console.log`` (hoặc ``os.devnull``).
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path


def _attach_windows_console() -> bool:
    """Bám vào console của tiến trình cha (nếu có) để CLI flags vẫn in ra."""
    try:
        import ctypes

        if not ctypes.windll.kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
            return False
        out = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        if sys.stdout is None:
            sys.stdout = out
        if sys.stderr is None:
            sys.stderr = out
        if sys.stdin is None:
            try:
                sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                sys.stdin = open(os.devnull, "r", encoding="utf-8")
        return True
    except Exception:  # noqa: BLE001
        return False


def _open_fallback(log_path: Path | None = None):
    try:
        if log_path is None:
            from vat import paths

            log_path = paths.logs_path("console.log")
        log_path = Path(log_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        return open(log_path, "a", encoding="utf-8", errors="replace", buffering=1)
    except Exception:  # noqa: BLE001
        return open(os.devnull, "w", encoding="utf-8")


def ensure_runtime_stdio(
    log_path: Path | None = None,
    *,
    is_windows: bool | None = None,
    attach_console: bool | None = None,
) -> bool:
    """Đảm bảo stdout/stderr/stdin luôn dùng được. Trả True khi đã cấp lại luồng."""
    if sys.stdout is not None and sys.stderr is not None:
        return False
    windows = sys.platform == "win32" if is_windows is None else is_windows
    if windows and attach_console is None:
        attach_console = _attach_windows_console
    if windows and attach_console is not None and attach_console():
        if sys.stdout is not None and sys.stderr is not None:
            return True
    if sys.stdout is None:
        sys.stdout = _open_fallback(log_path)
    if sys.stderr is None:
        sys.stderr = _open_fallback(log_path)
    if sys.stdin is None:
        sys.stdin = open(os.devnull, "r", encoding="utf-8")
    return True


def native_message(
    title: str, text: str, style: int = 0x40, *, is_windows: bool | None = None
) -> int:
    """Hộp thoại thông báo gốc của Windows (không cần console). Nơi khác trả 0."""
    windows = sys.platform == "win32" if is_windows is None else is_windows
    if not windows:
        return 0
    try:
        import ctypes

        return int(ctypes.windll.user32.MessageBoxW(None, text, title, style))
    except Exception:  # noqa: BLE001
        return 0


def write_crash_log(detail: str, path: Path | None = None) -> Path | None:
    """Ghi lỗi khởi động vào logs/crash.log để bản không console vẫn có dấu vết."""
    try:
        if path is None:
            from vat import paths

            path = paths.logs_path("crash.log")
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n===== {stamp} =====\n{detail.rstrip()}\n")
        return path
    except Exception:  # noqa: BLE001
        return None
