"""Cửa sổ overlay trong suốt, xuyên click, luôn nổi — chỉ vẽ chữ, không đụng game.

Tkinter chỉ được import bên trong thread cửa sổ: máy không có màn hình (CI,
Android) vẫn import module và test phần thuần được. Mọi lỗi mở cửa sổ đều
được báo qua `on_status`, không làm chết luồng âm thanh.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable

from vat.draw.commands import DrawAction
from vat.draw.model import Line, OverlayModel

TICK_S = 0.1
KEY_COLOR = "#010203"  # màu "trong suốt" của Windows, gần như không thể trùng nội dung
TEXT_COLOR = "#ffffff"
TIMER_COLOR = "#ffd166"
SHADOW_COLOR = "#000000"
FONT_FAMILY = "Segoe UI"


def target_rows(text: str, limit: int = 24) -> str:
    """Giới hạn số dòng để chữ dài không tràn hết màn hình."""
    rows = text.splitlines()
    if len(rows) <= limit:
        return text
    return "\n".join(rows[:limit]) + "\n…"


class TkOverlay:
    """Cửa sổ thật. Phải tạo và dùng trong đúng một thread (thread Tk)."""

    def __init__(
        self,
        *,
        font_size: int = 26,
        x: int = -1,
        y: int = -1,
        on_click_through_error: Callable[[str], None] | None = None,
    ) -> None:
        import tkinter as tk

        import vat.draw.model as model_mod

        self._tk = tk
        self._model_mod = model_mod
        self.font_size = max(14, min(72, int(font_size or 26)))
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.configure(bg=KEY_COLOR)
        for option, value in (("-topmost", True), ("-toolwindow", True)):
            try:
                self.root.attributes(option, value)
            except Exception:
                pass
        try:
            self.root.attributes("-transparentcolor", KEY_COLOR)
        except Exception:
            # Không hỗ trợ (không phải Windows): vẫn chạy với nền tối.
            pass

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        self.width = max(360, min(960, screen_w - 80))
        self.height = min(300, max(120, int(screen_h * 0.30)))
        px = (screen_w - self.width) // 2 if x is None or x < 0 else int(x)
        py = int(screen_h * 0.12) if y is None or y < 0 else int(y)
        self.root.geometry(f"{self.width}x{self.height}+{max(0, px)}+{max(0, py)}")

        self.canvas = tk.Canvas(
            self.root,
            width=self.width,
            height=self.height,
            bg=KEY_COLOR,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="both", expand=True)
        self.root.update_idletasks()
        self._make_click_through(on_click_through_error)
        self.root.deiconify()

    def _make_click_through(self, on_error: Callable[[str], None] | None) -> None:
        """WS_EX_LAYERED | WS_EX_TRANSPARENT: click xuyên qua overlay xuống game."""
        try:
            import ctypes

            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            gwl_exstyle = -20
            style = user32.GetWindowLongW(hwnd, gwl_exstyle)
            flags = 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000
            user32.SetWindowLongW(hwnd, gwl_exstyle, style | flags)
        except Exception as exc:  # noqa: BLE001 - only affects clicking through
            if on_error is not None:
                try:
                    on_error(str(exc))
                except Exception:
                    pass

    def show(self, lines: list[Line]) -> None:
        canvas = self.canvas
        canvas.delete("all")
        if not lines:
            return
        pad = 18
        y = pad
        for line in lines:
            is_timer = line.kind == "timer"
            size = self.font_size + (8 if is_timer else 0)
            color = TIMER_COLOR if is_timer else TEXT_COLOR
            body = target_rows(line.text)
            if is_timer:
                body = f"⏱ {body}"
            # Bóng đen 2px để chữ đọc được trên nền game sáng.
            shadow = canvas.create_text(
                pad + 2,
                y + 2,
                anchor="nw",
                text=body,
                fill=SHADOW_COLOR,
                font=(FONT_FAMILY, size, "bold"),
                width=self.width - pad * 2,
                justify="left",
            )
            box = canvas.bbox(shadow)
            canvas.create_text(
                pad,
                y,
                anchor="nw",
                text=body,
                fill=color,
                font=(FONT_FAMILY, size, "bold"),
                width=self.width - pad * 2,
                justify="left",
            )
            if box:
                y = box[3] + 10

    def after(self, ms: int, callback: Callable[[], None]) -> None:
        self.root.after(ms, callback)

    def mainloop(self) -> None:
        self.root.mainloop()

    def close(self) -> None:
        try:
            self.root.destroy()
        except Exception:
            pass


class OverlayController:
    """Cầu nối thread âm thanh ↔ thread Tk. `apply` an toàn từ mọi thread."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        font_size: int = 26,
        x: int = -1,
        y: int = -1,
        on_status: Callable[[str], None] | None = None,
        renderer_factory: Callable[..., TkOverlay] | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.font_size = font_size
        self.x = x
        self.y = y
        self._on_status = on_status
        self._renderer_factory = renderer_factory
        self._queue: queue.SimpleQueue[tuple[DrawAction, ...]] = queue.SimpleQueue()
        self._model = OverlayModel()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._window: TkOverlay | None = None
        self._failed = False
        self._lock = threading.Lock()

    # -- status -----------------------------------------------------------
    def _status(self, text: str) -> None:
        if self._on_status is not None:
            try:
                self._on_status(text)
            except Exception:
                pass

    # -- control ----------------------------------------------------------
    @property
    def failed(self) -> bool:
        return self._failed

    def start(self) -> None:
        with self._lock:
            if self._failed or (self._thread is not None and self._thread.is_alive()):
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, name="vat-overlay", daemon=True
            )
            self._status("đang mở…")
            self._thread.start()

    def set_enabled(self, value: bool) -> None:
        value = bool(value)
        self.enabled = value
        if value:
            self.start()
        else:
            self.stop()
            self._status("")

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)

    def apply(self, actions) -> None:
        """Queue validated DrawActions for the overlay thread."""
        if not self.enabled or self._failed or not actions:
            return
        self._queue.put(tuple(actions))

    def clear(self) -> None:
        if not self.enabled:
            return
        self._queue.put((DrawAction("clear"),))

    # -- Tk thread --------------------------------------------------------
    def _drain(self, now: float) -> None:
        self._model.clear()
        while True:
            try:
                actions = self._queue.get_nowait()
            except queue.Empty:
                break
            self._model.apply(actions, now)

    def _run(self) -> None:
        factory = self._renderer_factory or TkOverlay
        try:
            window = factory(font_size=self.font_size, x=self.x, y=self.y)
        except Exception as exc:  # noqa: BLE001 - overlay must never break audio
            self._failed = True
            self.enabled = False
            self._status(f"không mở được overlay: {exc}")
            return
        self._window = window
        self._drain(time.monotonic())
        self._status("đang bật (thử nghiệm)")
        try:
            window.after(int(TICK_S * 1000), self._tick)
            window.mainloop()
        except Exception as exc:  # noqa: BLE001
            self._failed = True
            self.enabled = False
            self._status(f"overlay lỗi: {exc}")
        finally:
            self._window = None

    def _tick(self) -> None:
        window = self._window
        if window is None:
            return
        if self._stop.is_set():
            window.close()
            return
        now = time.monotonic()
        while True:
            try:
                actions = self._queue.get_nowait()
            except queue.Empty:
                break
            self._model.apply(actions, now)
        try:
            window.show(self._model.lines(now))
        except Exception as exc:  # noqa: BLE001 - keep the window alive
            self._status(f"overlay lỗi: {exc}")
        window.after(int(TICK_S * 1000), self._tick)


__all__ = ["OverlayController", "TkOverlay", "target_rows"]
