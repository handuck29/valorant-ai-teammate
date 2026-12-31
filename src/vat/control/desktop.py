"""Backend gửi chuột/bàn phím thật trên Windows (ctypes, không cần thư viện ngoài).

Mọi hàm ở đây là phần "tay chân" cuối cùng; lớp service vẫn kiểm tra quyền,
danh sách trắng và cửa sổ foreground trước khi gọi. Trên hệ điều hành khác,
`create_backend()` trả về backend không khả dụng để app vẫn chạy bình thường.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from vat.control.actions import APP_COMMANDS, MODIFIER_KEYS


class DesktopError(RuntimeError):
    """A desktop action failed or is not available on this machine."""


class DesktopBackend:
    name = "base"

    def available(self) -> tuple[bool, str]:
        return False, "Chưa có backend điều khiển"

    def screen_size(self) -> tuple[int, int]:
        return 0, 0

    def foreground_process(self) -> str:
        return ""

    def open_app(self, app: str) -> str:
        raise DesktopError("Chưa có backend điều khiển")

    def open_url(self, url: str) -> str:
        raise DesktopError("Chưa có backend điều khiển")

    def type_text(self, text: str) -> str:
        raise DesktopError("Chưa có backend điều khiển")

    def press_keys(self, keys: str) -> str:
        raise DesktopError("Chưa có backend điều khiển")

    def click(self, x: int, y: int, *, button: str = "left", clicks: int = 1) -> str:
        raise DesktopError("Chưa có backend điều khiển")

    def move(self, x: int, y: int) -> str:
        raise DesktopError("Chưa có backend điều khiển")

    def scroll(self, amount: int) -> str:
        raise DesktopError("Chưa có backend điều khiển")

    def drag(
        self, x1: int, y1: int, x2: int, y2: int, *, duration: float = 0.3
    ) -> str:
        raise DesktopError("Chưa có backend điều khiển")

    def release_all(self) -> None:
        return None


class UnsupportedDesktopBackend(DesktopBackend):
    name = "unavailable"

    def __init__(self, reason: str = "") -> None:
        self.reason = reason or "Điều khiển máy chỉ hoạt động trên Windows."

    def available(self) -> tuple[bool, str]:
        return False, self.reason

    def open_app(self, app: str) -> str:
        raise DesktopError(self.reason)

    def open_url(self, url: str) -> str:
        raise DesktopError(self.reason)

    def type_text(self, text: str) -> str:
        raise DesktopError(self.reason)

    def press_keys(self, keys: str) -> str:
        raise DesktopError(self.reason)

    def click(self, x: int, y: int, *, button: str = "left", clicks: int = 1) -> str:
        raise DesktopError(self.reason)

    def move(self, x: int, y: int) -> str:
        raise DesktopError(self.reason)

    def scroll(self, amount: int) -> str:
        raise DesktopError(self.reason)

    def drag(
        self, x1: int, y1: int, x2: int, y2: int, *, duration: float = 0.3
    ) -> str:
        raise DesktopError(self.reason)


_VK_BY_NAME: dict[str, int] = {
    "ctrl": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "enter": 0x0D,
    "esc": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "capslock": 0x14,
    "printscreen": 0x2C,
    "minus": 0xBD,
    "equals": 0xBB,
    "comma": 0xBC,
    "period": 0xBE,
    "slash": 0xBF,
    "backslash": 0xDC,
    "semicolon": 0xBA,
    "apostrophe": 0xDE,
    "bracketleft": 0xDB,
    "bracketright": 0xDD,
    "grave": 0xC0,
}
for _letter in "abcdefghijklmnopqrstuvwxyz":
    _VK_BY_NAME[_letter] = ord(_letter.upper())
for _digit in "0123456789":
    _VK_BY_NAME[_digit] = ord(_digit)
for _n in range(1, 25):
    _VK_BY_NAME[f"f{_n}"] = 0x70 + _n - 1


def key_vk(name: str) -> int:
    vk = _VK_BY_NAME.get(str(name).lower())
    if vk is None:
        raise DesktopError(f"Phím không hỗ trợ: {name!r}")
    return vk


def _known_app_paths(app: str) -> list[Path]:
    """Các đường dẫn cài đặt phổ biến khi app không có trong PATH."""
    roots = [
        os.environ.get("ProgramFiles", ""),
        os.environ.get("ProgramFiles(x86)", ""),
        os.environ.get("LOCALAPPDATA", ""),
        os.environ.get("APPDATA", ""),
    ]
    office = "Microsoft Office/root/Office16"
    relative = {
        "chrome": [
            Path("Google/Chrome/Application/chrome.exe"),
            Path("Google/Chrome Beta/Application/chrome.exe"),
        ],
        "edge": [Path("Microsoft/Edge/Application/msedge.exe")],
        "firefox": [
            Path("Mozilla Firefox/firefox.exe"),
            Path("Mozilla Firefox Beta/firefox.exe"),
        ],
        "brave": [
            Path("BraveSoftware/Brave-Browser/Application/brave.exe"),
        ],
        "coccoc": [
            Path("CocCoc/Browser/Application/browser.exe"),
            Path("CocCoc/Browser/Application/coccoc.exe"),
        ],
        "spotify": [Path("Microsoft/WindowsApps/Spotify.exe")],
        "discord": [Path("Discord/Update.exe")],
        "zalo": [
            Path("Programs/Zalo/Zalo.exe"),
            Path("Zalo/Zalo.exe"),
            Path("Zalo/zalo.exe"),
        ],
        "telegram": [
            Path("Telegram Desktop/Telegram.exe"),
            Path("Programs/Telegram Desktop/Telegram.exe"),
        ],
        "word": [
            Path(office + "/WINWORD.EXE"),
            Path("Microsoft Office/root/Office15/WINWORD.EXE"),
        ],
        "excel": [
            Path(office + "/EXCEL.EXE"),
            Path("Microsoft Office/root/Office15/EXCEL.EXE"),
        ],
        "powerpoint": [
            Path(office + "/POWERPNT.EXE"),
            Path("Microsoft Office/root/Office15/POWERPNT.EXE"),
        ],
        "outlook": [
            Path(office + "/OUTLOOK.EXE"),
            Path("Microsoft Office/root/Office15/OUTLOOK.EXE"),
        ],
        "vscode": [
            Path("Programs/Microsoft VS Code/Code.exe"),
            Path("Microsoft VS Code/Code.exe"),
        ],
        "vlc": [Path("VideoLAN/VLC/vlc.exe")],
    }.get(app, [])
    out: list[Path] = []
    for root in roots:
        if not root:
            continue
        for rel in relative:
            out.append(Path(root) / rel)
    return out


class WindowsDesktopBackend(DesktopBackend):
    name = "windows"

    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_SCANCODE = 0x0008
    KEYEVENTF_UNICODE = 0x0004

    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_MIDDLEDOWN = 0x0020
    MOUSEEVENTF_MIDDLEUP = 0x0040
    MOUSEEVENTF_WHEEL = 0x0800

    _MOUSE_FLAGS = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise DesktopError("Điều khiển máy chỉ hoạt động trên Windows.")
        import ctypes
        from ctypes import wintypes

        from vat.audio.ptt import WindowsPttBackend

        self._ctypes = ctypes
        self._wintypes = wintypes
        ulong_ptr = ctypes.c_size_t

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ulong_ptr),
            ]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", wintypes.LONG),
                ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ulong_ptr),
            ]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [
                ("uMsg", wintypes.DWORD),
                ("wParamL", wintypes.WORD),
                ("wParamH", wintypes.WORD),
            ]

        class INPUTUNION(ctypes.Union):
            _fields_ = [
                ("ki", KEYBDINPUT),
                ("mi", MOUSEINPUT),
                ("hi", HARDWAREINPUT),
            ]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]

        self._INPUT = INPUT
        self._KEYBDINPUT = KEYBDINPUT
        self._MOUSEINPUT = MOUSEINPUT
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.SendInput.argtypes = [
            wintypes.UINT,
            ctypes.POINTER(INPUT),
            ctypes.c_int,
        ]
        self._user32.SendInput.restype = wintypes.UINT
        self._user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        self._user32.MapVirtualKeyW.restype = wintypes.UINT
        self._user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        self._user32.SetCursorPos.restype = wintypes.BOOL
        self._user32.mouse_event.argtypes = [
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_size_t,
        ]
        self._user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        self._user32.GetSystemMetrics.restype = ctypes.c_int
        self._foreground = WindowsPttBackend()
        self._lock = threading.RLock()
        self._down_keys: set[int] = set()
        self._down_buttons: set[str] = set()

    def available(self) -> tuple[bool, str]:
        return True, "Windows SendInput"

    def foreground_process(self) -> str:
        try:
            return self._foreground.foreground_process()
        except Exception:
            return ""

    def _virtual_rect(self) -> tuple[int, int, int, int]:
        gm = self._user32.GetSystemMetrics
        left = gm(76)  # SM_XVIRTUALSCREEN
        top = gm(77)  # SM_YVIRTUALSCREEN
        width = gm(78)  # SM_CXVIRTUALSCREEN
        height = gm(79)  # SM_CYVIRTUALSCREEN
        return left, top, width, height

    def screen_size(self) -> tuple[int, int]:
        return int(self._user32.GetSystemMetrics(0)), int(self._user32.GetSystemMetrics(1))

    def _check_point(self, x: int, y: int) -> None:
        left, top, width, height = self._virtual_rect()
        if width <= 0 or height <= 0:
            raise DesktopError("Không đọc được kích thước màn hình.")
        if not (left <= x < left + width and top <= y < top + height):
            raise DesktopError(
                f"Toạ độ ({x},{y}) nằm ngoài màn hình ({left}..{left + width - 1}, "
                f"{top}..{top + height - 1})."
            )

    def _send_input(self, event: Any) -> None:
        ctypes = self._ctypes
        sent = self._user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(self._INPUT))
        if sent != 1:
            raise DesktopError(f"SendInput thất bại (mã {ctypes.get_last_error()}).")

    def _send_vk(self, vk: int, *, up: bool) -> None:
        ctypes = self._ctypes
        scan = int(self._user32.MapVirtualKeyW(vk, 0)) & 0xFF
        if scan:
            flags = self.KEYEVENTF_SCANCODE | (self.KEYEVENTF_KEYUP if up else 0)
            event = self._INPUT(type=1)
            event.u.ki = self._KEYBDINPUT(0, scan, flags, 0, 0)
        else:
            flags = self.KEYEVENTF_KEYUP if up else 0
            event = self._INPUT(type=1)
            event.u.ki = self._KEYBDINPUT(vk, 0, flags, 0, 0)
        self._send_input(event)

    def _send_unicode(self, unit: int, *, up: bool) -> None:
        flags = self.KEYEVENTF_UNICODE | (self.KEYEVENTF_KEYUP if up else 0)
        event = self._INPUT(type=1)
        event.u.ki = self._KEYBDINPUT(0, unit, flags, 0, 0)
        self._send_input(event)

    def _mouse_event(self, flags: int, data: int = 0) -> None:
        self._user32.mouse_event(flags, 0, 0, data, 0)

    def _tap_vk(self, vk: int) -> None:
        with self._lock:
            self._down_keys.add(vk)
            self._send_vk(vk, up=False)
            try:
                time.sleep(0.005)
            finally:
                self._send_vk(vk, up=True)
                self._down_keys.discard(vk)

    def release_all(self) -> None:
        """Best-effort release of every key/mouse button this process pressed."""
        with self._lock:
            for vk in list(self._down_keys):
                try:
                    self._send_vk(vk, up=True)
                except Exception:
                    pass
            self._down_keys.clear()
            for button in list(self._down_buttons):
                flags = self._MOUSE_FLAGS.get(button, (0, 0))[1]
                try:
                    self._mouse_event(flags)
                except Exception:
                    pass
            self._down_buttons.clear()

    # --- actions ---------------------------------------------------------
    def open_app(self, app: str) -> str:
        commands = APP_COMMANDS.get(app)
        if not commands:
            raise DesktopError(f"App không được hỗ trợ: {app!r}")

        last_error: Exception | None = None
        for command in commands:
            try:
                os.startfile(command)  # type: ignore[attr-defined] - Windows only
                return f"Đã mở {app}"
            except OSError as exc:
                last_error = exc
            except Exception as exc:  # noqa: BLE001 - try next candidate
                last_error = exc
            found = shutil.which(command)
            if found:
                try:
                    from vat.proc import hidden_process_kwargs

                    subprocess.Popen([found], close_fds=True, **hidden_process_kwargs())
                    return f"Đã mở {app}"
                except OSError as exc:
                    last_error = exc
        for path in _known_app_paths(app):
            if path.exists():
                try:
                    from vat.proc import hidden_process_kwargs

                    subprocess.Popen(
                        [str(path)], close_fds=True, **hidden_process_kwargs()
                    )
                    return f"Đã mở {app}"
                except OSError as exc:
                    last_error = exc
        raise DesktopError(
            f"Không mở được {app}." + (f" ({last_error})" if last_error else "")
        )

    def open_url(self, url: str) -> str:
        try:
            os.startfile(url)  # type: ignore[attr-defined] - Windows only
            return "Đã mở trang web"
        except Exception as exc:  # noqa: BLE001
            raise DesktopError(f"Không mở được URL: {exc}") from exc

    def type_text(self, text: str) -> str:
        for ch in text:
            if ch == "\r":
                continue
            if ch == "\n":
                self._tap_vk(0x0D)
                continue
            if ch == "\t":
                self._tap_vk(0x09)
                continue
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):
                unit = int.from_bytes(data[i : i + 2], "little")
                with self._lock:
                    self._send_unicode(unit, up=False)
                    self._send_unicode(unit, up=True)
            time.sleep(0.0005)
        return f"Đã gõ {len(text)} ký tự"

    def press_keys(self, keys: str) -> str:
        parts = keys.split("+")
        vks = [(p, key_vk(p)) for p in parts]
        with self._lock:
            held: list[int] = []
            try:
                for name, vk in vks:
                    if name in MODIFIER_KEYS:
                        self._send_vk(vk, up=False)
                        self._down_keys.add(vk)
                        held.append(vk)
                for name, vk in vks:
                    if name not in MODIFIER_KEYS:
                        self._send_vk(vk, up=False)
                        self._down_keys.add(vk)
                        time.sleep(0.005)
                        self._send_vk(vk, up=True)
                        self._down_keys.discard(vk)
            finally:
                for vk in reversed(held):
                    try:
                        self._send_vk(vk, up=True)
                    except Exception:
                        pass
                    self._down_keys.discard(vk)
        return f"Đã bấm {keys}"

    def click(self, x: int, y: int, *, button: str = "left", clicks: int = 1) -> str:
        flags = self._MOUSE_FLAGS.get(button)
        if flags is None:
            raise DesktopError(f"Nút chuột không hỗ trợ: {button!r}")
        self._check_point(x, y)
        down, up = flags
        with self._lock:
            if not self._user32.SetCursorPos(int(x), int(y)):
                raise DesktopError(f"Không di chuyển được con trỏ tới ({x},{y}).")
            for i in range(max(1, min(2, int(clicks)))):
                self._mouse_event(down)
                self._down_buttons.add(button)
                try:
                    time.sleep(0.01)
                finally:
                    self._mouse_event(up)
                    self._down_buttons.discard(button)
                if i + 1 < clicks:
                    time.sleep(0.05)
        return f"Đã click {button} tại ({x},{y})"

    def move(self, x: int, y: int) -> str:
        self._check_point(x, y)
        with self._lock:
            if not self._user32.SetCursorPos(int(x), int(y)):
                raise DesktopError(f"Không di chuyển được con trỏ tới ({x},{y}).")
        return f"Đã di chuyển con trỏ tới ({x},{y})"

    def scroll(self, amount: int) -> str:
        with self._lock:
            self._mouse_event(self.MOUSEEVENTF_WHEEL, int(amount) * 120)
        return f"Đã cuộn {amount}"

    def drag(
        self, x1: int, y1: int, x2: int, y2: int, *, duration: float = 0.3
    ) -> str:
        self._check_point(x1, y1)
        self._check_point(x2, y2)
        try:
            seconds = float(duration)
        except (TypeError, ValueError):
            seconds = 0.3
        if seconds != seconds or seconds <= 0:
            seconds = 0.3
        seconds = max(0.05, min(2.0, seconds))
        steps = max(2, min(120, int(round(seconds / 0.02))))
        x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
        with self._lock:
            if not self._user32.SetCursorPos(x1, y1):
                raise DesktopError(f"Không di chuyển được con trỏ tới ({x1},{y1}).")
            self._mouse_event(self.MOUSEEVENTF_LEFTDOWN)
            self._down_buttons.add("left")
            try:
                time.sleep(0.005)
                for i in range(1, steps + 1):
                    x = int(round(x1 + (x2 - x1) * i / steps))
                    y = int(round(y1 + (y2 - y1) * i / steps))
                    if not self._user32.SetCursorPos(x, y):
                        raise DesktopError(f"Không di chuyển được con trỏ tới ({x},{y}).")
                    time.sleep(seconds / steps)
            finally:
                try:
                    self._mouse_event(self.MOUSEEVENTF_LEFTUP)
                finally:
                    self._down_buttons.discard("left")
        return f"Đã kéo từ ({x1},{y1}) tới ({x2},{y2})"


def create_backend() -> DesktopBackend:
    """Windows backend if possible, otherwise an informative unavailable one."""
    if sys.platform != "win32":
        return UnsupportedDesktopBackend("Điều khiển máy chỉ hoạt động trên Windows.")
    try:
        return WindowsDesktopBackend()
    except Exception as exc:  # noqa: BLE001 - app must still start without input control
        return UnsupportedDesktopBackend(f"Không khởi tạo được điều khiển máy: {exc}")
