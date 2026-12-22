"""Quyền điều khiển máy chỉ nằm trong RAM và luôn bắt đầu ở trạng thái TẮT.

Không có cờ `enabled` trong config.toml: mỗi lần mở app quyền đều tắt. Khi bật,
quyền tự hết hạn sau một khoảng thời gian để một lần bấm nhầm không mở máy mãi mãi.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

MIN_TTL_S = 30.0
MAX_TTL_S = 2 * 60 * 60.0
DEFAULT_TTL_S = 15 * 60.0


class ControlDisabled(PermissionError):
    """Raised when an action is attempted without an active permission."""


@dataclass(frozen=True)
class PermissionSnapshot:
    enabled: bool
    changed_at: float
    expires_at: float
    reason: str
    remaining_s: float = 0.0

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "changed_at": round(self.changed_at, 3),
            "expires_at": round(self.expires_at, 3),
            "reason": self.reason,
            "remaining_s": round(max(0.0, self.remaining_s), 1),
        }


class ControlPermission:
    """Thread-safe on/off permission with an automatic expiry."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        default_ttl_s: float = DEFAULT_TTL_S,
    ) -> None:
        self._clock = clock
        self._default_ttl_s = float(default_ttl_s)
        self._lock = threading.RLock()
        self._enabled = False
        self._changed_at = 0.0
        self._expires_at = 0.0
        self._reason = "Mặc định tắt"

    def _ttl(self, ttl_s: float | None) -> float:
        value = self._default_ttl_s if ttl_s is None else float(ttl_s)
        if value != value:  # NaN
            value = self._default_ttl_s
        return max(MIN_TTL_S, min(MAX_TTL_S, value))

    def set(
        self,
        enabled: bool,
        *,
        reason: str = "",
        ttl_s: float | None = None,
    ) -> PermissionSnapshot:
        """Turn permission on/off and return the new snapshot."""
        with self._lock:
            now = self._clock()
            if enabled:
                self._enabled = True
                self._changed_at = now
                self._expires_at = now + self._ttl(ttl_s)
                self._reason = (reason or "Đã bật quyền điều khiển").strip()
            else:
                self._enabled = False
                self._changed_at = now
                self._expires_at = 0.0
                self._reason = (reason or "Đã tắt quyền điều khiển").strip()
            return self._snapshot_locked(now)

    def _snapshot_locked(self, now: float) -> PermissionSnapshot:
        if self._enabled and self._expires_at and now >= self._expires_at:
            self._enabled = False
            self._changed_at = now
            self._expires_at = 0.0
            self._reason = "Hết thời hạn — quyền tự tắt"
        remaining = 0.0
        if self._enabled and self._expires_at:
            remaining = max(0.0, self._expires_at - now)
        return PermissionSnapshot(
            enabled=self._enabled,
            changed_at=self._changed_at,
            expires_at=self._expires_at,
            reason=self._reason,
            remaining_s=remaining,
        )

    def snapshot(self) -> PermissionSnapshot:
        with self._lock:
            return self._snapshot_locked(self._clock())

    def require(self) -> PermissionSnapshot:
        snap = self.snapshot()
        if not snap.enabled:
            raise ControlDisabled(
                "Quyền điều khiển máy đang tắt. Bật công tắc trong dashboard trước."
            )
        return snap
