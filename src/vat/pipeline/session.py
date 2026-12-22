"""Session state: cooldown, budget, mute, barge-in and dedupe."""

from __future__ import annotations

from collections import deque
from enum import Enum

from vat.config import GateConfig
from vat.util.text import normalize


class Decision(str, Enum):
    SPEAK = "speak"
    DROP_MUTED = "muted"
    DROP_COOLDOWN = "cooldown"
    DROP_BUDGET = "budget"


class Session:
    def __init__(self, cfg: GateConfig) -> None:
        self.cfg = cfg
        self._spoken: deque[float] = deque()
        self._last: float | None = None
        self.muted = False
        # Tăng mỗi lần bấm "Bắt đầu trận" — dùng để reset hạn mức xem màn hình.
        self.match_epoch = 0

    def set_muted(self, value: bool) -> None:
        self.muted = value

    def begin_round(self) -> None:
        self._spoken.clear()

    def begin_match(self) -> None:
        self._spoken.clear()
        self._last = None
        self.match_epoch += 1

    def decide(self, now: float) -> Decision:
        if self.muted:
            return Decision.DROP_MUTED
        if self._last is not None and now - self._last < self.cfg.cooldown_s:
            return Decision.DROP_COOLDOWN
        self._prune(now)
        if len(self._spoken) >= self.cfg.max_per_10min:
            return Decision.DROP_BUDGET
        return Decision.SPEAK

    def note_spoken(self, now: float) -> None:
        self._spoken.append(now)
        self._last = now

    def _prune(self, now: float) -> None:
        while self._spoken and now - self._spoken[0] > 600.0:
            self._spoken.popleft()


def should_interrupt(
    *, ai_speaking: bool, voice_active_s: float, threshold_s: float = 0.3
) -> bool:
    return ai_speaking and voice_active_s >= threshold_s


class Dedupe:
    """Drop the same sentence picked up by both mic and loopback."""

    def __init__(self, window_s: float = 2.0) -> None:
        self.window_s = window_s
        self._seen: dict[str, tuple[str, float]] = {}

    def is_duplicate(self, text: str, source: str, now: float) -> bool:
        key = normalize(text)
        if not key:
            return True
        prev = self._seen.get(key)
        self._seen[key] = (source, now)
        if prev is None:
            return False
        prev_source, prev_time = prev
        return prev_source != source and (now - prev_time) <= self.window_s


def estimate_cost(usage: dict, price_in_per_1m: float = 0.0, price_out_per_1m: float = 0.0) -> float:
    prompt = float(usage.get("prompt_tokens", 0) or 0)
    completion = float(usage.get("completion_tokens", 0) or 0)
    return (prompt / 1e6) * price_in_per_1m + (completion / 1e6) * price_out_per_1m


class CostMeter:
    def __init__(self, budget_usd: float = 0.0) -> None:
        self.budget_usd = budget_usd
        self.total = 0.0
        self.exceeded = False
        self.exceeded_logged = False

    def add(self, usd: float) -> None:
        self.total += max(usd, 0.0)
        if self.budget_usd > 0 and self.total > self.budget_usd:
            self.exceeded = True

    def set_budget(self, budget_usd: float) -> None:
        """Update the limit from the dashboard; re-arm the one-time warning."""
        self.budget_usd = max(float(budget_usd or 0.0), 0.0)
        self.exceeded_logged = False
        self.exceeded = self.budget_usd > 0 and self.total > self.budget_usd

    def over_budget(self) -> bool:
        return self.budget_usd > 0 and self.total > self.budget_usd
