"""Trạng thái overlay: chữ có hạn, đồng hồ đếm ngược. Thuần, test được mọi nơi."""

from __future__ import annotations

from dataclasses import dataclass

from vat.draw.commands import DrawAction

MAX_LINES = 6


@dataclass(frozen=True)
class Line:
    """One rendered line."""

    text: str
    kind: str = "text"
    remaining: float = 0.0


@dataclass
class _Item:
    kind: str
    text: str
    expires_at: float | None  # None = stays until cleared
    total: float = 0.0


def format_remaining(seconds: float) -> str:
    """0:07 / 1:05 style, never negative."""
    total = max(0, int(seconds + 0.999))  # ceil: 0.2s left still shows 0:01
    return f"{total // 60}:{total % 60:02d}"


class OverlayModel:
    """What should currently be on screen."""

    def __init__(self, max_lines: int = MAX_LINES) -> None:
        self.max_lines = max(1, int(max_lines))
        self._items: list[_Item] = []

    def clear(self) -> None:
        self._items.clear()

    def apply(self, actions, now: float) -> None:
        for action in actions:
            if not isinstance(action, DrawAction):
                continue
            if action.kind == "clear":
                self.clear()
            elif action.kind == "timer":
                self._put(
                    _Item(
                        kind="timer",
                        text=action.label or "Bom",
                        expires_at=now + action.seconds,
                        total=action.seconds,
                    )
                )
            elif action.kind == "text" and action.text:
                expires_at = now + action.ttl_s if action.ttl_s > 0 else None
                self._put(_Item(kind="text", text=action.text, expires_at=expires_at))

    def _put(self, item: _Item) -> None:
        """Replace a same-kind same-text item instead of stacking duplicates."""
        for i, existing in enumerate(self._items):
            if existing.kind == item.kind and existing.text == item.text:
                self._items[i] = item
                return
        self._items.append(item)
        if len(self._items) > self.max_lines:
            del self._items[: len(self._items) - self.max_lines]

    def lines(self, now: float) -> list[Line]:
        """Current lines, dropping anything expired."""
        kept: list[_Item] = []
        out: list[Line] = []
        for item in self._items:
            if item.expires_at is not None and now >= item.expires_at:
                continue
            kept.append(item)
            if item.kind == "timer":
                out.append(
                    Line(
                        text=f"{item.text} {format_remaining(item.expires_at - now)}",
                        kind="timer",
                        remaining=max(0.0, item.expires_at - now),
                    )
                )
            else:
                out.append(Line(text=item.text, kind="text"))
        self._items = kept
        return out

    def active(self, now: float) -> bool:
        return bool(self.lines(now))
