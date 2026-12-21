"""Chặn May tự nghe giọng mình sau khi nói."""

from __future__ import annotations


class EchoGuard:
    """Remembers how long May spoke so captured audio can be ignored."""

    def __init__(self, sample_rate: int = 16000, tail_ms: int = 300) -> None:
        self.sample_rate = sample_rate
        self.tail_s = tail_ms / 1000.0
        self._until = 0.0

    def note_tts(self, duration_s: float, now: float) -> None:
        self._until = max(self._until, now + max(duration_s, 0.0) + self.tail_s)

    def is_echo(self, now: float) -> bool:
        return now < self._until

    def remaining(self, now: float) -> float:
        return max(0.0, self._until - now)

    def reset(self) -> None:
        self._until = 0.0
