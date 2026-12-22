"""Giới hạn tần suất xem màn hình: cooldown + số lần mỗi trận."""

from __future__ import annotations


class VisionLimiter:
    """Pure counters reset when a new match starts (`session.match_epoch`)."""

    def __init__(self) -> None:
        self._epoch = 0
        self._last: float | None = None
        self._count = 0

    def _sync_epoch(self, epoch: int) -> None:
        if epoch != self._epoch:
            self._epoch = epoch
            self._last = None
            self._count = 0

    def check(
        self,
        now: float,
        epoch: int,
        *,
        cooldown_s: float,
        max_per_match: int,
    ) -> str | None:
        """Return 'cooldown', 'limit' or None when a capture is allowed."""
        self._sync_epoch(epoch)
        if self._last is not None and cooldown_s > 0 and (now - self._last) < cooldown_s:
            return "cooldown"
        if max_per_match > 0 and self._count >= max_per_match:
            return "limit"
        return None

    def note(self, now: float, epoch: int) -> None:
        self._sync_epoch(epoch)
        self._count += 1
        self._last = now

    @property
    def count(self) -> int:
        return self._count
