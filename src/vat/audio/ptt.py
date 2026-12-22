"""Tự giữ phím push-to-talk khi May nói (mặc định tắt, chỉ Windows).

Team Voice Chat của Valorant là PTT-only. Gửi phím tự động vào game là vùng xám
chính sách Riot ("taking actions on your behalf"), nên phần này mặc định tắt và
chỉ bật khi người dùng tự chịu rủi ro.

`PttController` là logic thuần (test được mọi nơi). `WindowsPttBackend` mới là
phần gửi phím bằng SendInput và kiểm tra cửa sổ foreground.
"""

from __future__ import annotations

import sys
import time
from typing import Callable, Protocol


class PttBackend(Protocol):
    def is_foreground(self) -> bool: ...

    def press(self, key: str) -> None: ...

    def release(self, key: str) -> None: ...


def hotkey_vk(key: str) -> int | None:
    """Map A-Z / 0-9 / F1-F24 to a Windows virtual-key code."""
    text = str(key or "").strip().upper()
    if len(text) == 1 and text.isascii() and text.isalnum():
        return ord(text)
    if text.startswith("F") and text[1:].isdigit():
        number = int(text[1:])
        if 1 <= number <= 24:
            return 0x70 + number - 1
    return None


def process_name_matches_valorant(path: str) -> bool:
    """True when the foreground executable is VALORANT (not Riot Client)."""
    base = str(path or "").replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    return "valorant" in base


class PttController:
    """Hold the PTT key only while May's audio is playing and VALORANT is focused.

    Safety rules:
    - never press when disabled / not foreground / not speaking;
    - release on silence after `tail_ms`, on focus loss, on disable, on cancel;
    - release after `max_hold_s` and stay released until the current utterance
      ends (a runaway TTS must not hold the key forever).
    """

    def __init__(
        self,
        backend: PttBackend,
        config_provider: Callable[[], object],
        *,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.backend = backend
        self.config_provider = config_provider
        self.on_error = on_error
        self._held = False
        self._key = ""
        self._pressed_at = 0.0
        self._last_speaking = 0.0
        self._blocked = False
        self._last_status = "tắt"

    @property
    def held(self) -> bool:
        return self._held

    @property
    def key(self) -> str:
        return self._key

    @property
    def status(self) -> str:
        return self._last_status

    def _report(self, message: str) -> None:
        self._last_status = message
        if self.on_error is not None:
            self.on_error(message)

    def _release_now(self) -> None:
        if not self._held:
            return
        key = self._key
        self._held = False
        self._key = ""
        try:
            self.backend.release(key)
            self._last_status = "đã nhả " + key
        except Exception as exc:  # noqa: BLE001 - never break the audio loop
            self._report(f"Không nhả được phím PTT {key}: {exc}")

    def release(self) -> None:
        """Shutdown / panic: release immediately, no tail."""
        self._blocked = True
        self._release_now()

    def cancel(self) -> None:
        """Barge-in: May stopped talking, let go of the key without waiting for tail."""
        self._blocked = True
        self._release_now()

    def tick(self, *, speaking: bool, now: float | None = None) -> None:
        moment = time.monotonic() if now is None else now
        cfg = self.config_provider()
        enabled = bool(getattr(cfg, "enabled", False))
        key = str(getattr(cfg, "key", "V") or "V").strip().upper()
        try:
            max_hold = float(getattr(cfg, "max_hold_s", 20.0) or 20.0)
        except (TypeError, ValueError):
            max_hold = 20.0
        try:
            tail_s = max(0, int(getattr(cfg, "tail_ms", 150) or 0)) / 1000.0
        except (TypeError, ValueError):
            tail_s = 0.15

        if not enabled:
            self._blocked = False
            self._release_now()
            self._last_status = "tắt"
            return

        if self._held and self._key != key:
            # Key changed in the dashboard: let go of the old one first.
            self._release_now()

        if not speaking:
            self._blocked = False
            if self._held and (moment - self._last_speaking) >= tail_s:
                self._release_now()
            return

        self._last_speaking = moment

        if self._held:
            if (moment - self._pressed_at) >= max_hold:
                self._release_now()
                self._blocked = True
                self._report(
                    f"Auto-PTT đã tự nhả phím {key} sau {max_hold:.0f} giây "
                    "(quá thời gian giữ tối đa)."
                )
                return
            if not self._foreground():
                self._release_now()
                return
            self._last_status = "đang giữ " + self._key
            return

        if self._blocked:
            return

        if not self._foreground():
            return

        try:
            self.backend.press(key)
        except Exception as exc:  # noqa: BLE001 - never break the audio loop
            self._blocked = True
            self._report(f"Không gửi được phím PTT {key}: {exc}")
            return
        self._held = True
        self._key = key
        self._pressed_at = moment
        self._last_status = "đang giữ " + key

    def _foreground(self) -> bool:
        try:
            return bool(self.backend.is_foreground())
        except Exception as exc:  # noqa: BLE001 - report once, stop this utterance
            self._blocked = True
            self._report(f"Không kiểm tra được cửa sổ VALORANT: {exc}")
            return False


class WindowsPttBackend:
    """SendInput scan codes + foreground process check (Windows only)."""

    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_SCANCODE = 0x0008
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Auto-PTT chỉ hoạt động trên Windows.")
        import ctypes
        from ctypes import wintypes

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
        # use_last_error=True lets ctypes.get_last_error() report why a call failed.
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._user32.GetForegroundWindow.restype = wintypes.HWND
        self._user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self._user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        self._user32.MapVirtualKeyW.restype = wintypes.UINT
        self._user32.SendInput.argtypes = [
            wintypes.UINT,
            ctypes.POINTER(INPUT),
            ctypes.c_int,
        ]
        self._user32.SendInput.restype = wintypes.UINT
        self._kernel32.OpenProcess.argtypes = [
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        self._kernel32.OpenProcess.restype = wintypes.HANDLE
        self._kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    def foreground_process(self) -> str:
        ctypes = self._ctypes
        wintypes = self._wintypes
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = wintypes.DWORD(0)
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        handle = self._kernel32.OpenProcess(
            self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value
        )
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(1024)
            ok = self._kernel32.QueryFullProcessImageNameW(
                handle, 0, buffer, ctypes.byref(size)
            )
            return buffer.value if ok else ""
        finally:
            self._kernel32.CloseHandle(handle)

    def is_foreground(self) -> bool:
        return process_name_matches_valorant(self.foreground_process())

    def _send(self, vk: int, *, up: bool) -> None:
        ctypes = self._ctypes
        scan = int(self._user32.MapVirtualKeyW(vk, 0)) & 0xFF
        if not scan:
            raise OSError(f"Không lấy được scan code cho phím (VK {vk}).")
        flags = self.KEYEVENTF_SCANCODE | (self.KEYEVENTF_KEYUP if up else 0)
        event = self._INPUT(type=self.INPUT_KEYBOARD)
        event.u.ki = self._KEYBDINPUT(0, scan, flags, 0, 0)
        sent = self._user32.SendInput(
            1, ctypes.byref(event), ctypes.sizeof(self._INPUT)
        )
        if sent != 1:
            raise OSError(f"SendInput thất bại (mã {ctypes.get_last_error()})")

    def press(self, key: str) -> None:
        vk = hotkey_vk(key)
        if vk is None:
            raise ValueError(f"Phím PTT không hợp lệ: {key!r}")
        self._send(vk, up=False)

    def release(self, key: str) -> None:
        vk = hotkey_vk(key)
        if vk is None:
            raise ValueError(f"Phím PTT không hợp lệ: {key!r}")
        self._send(vk, up=True)
