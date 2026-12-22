"""Lệnh vẽ lên màn hình do LLM trả về: kiểm tra và chuẩn hoá trước khi vẽ."""

from __future__ import annotations

from dataclasses import dataclass

MAX_ACTIONS = 4
MAX_TEXT = 160
MAX_SECONDS = 900.0
MIN_SECONDS = 1.0
MAX_TTL = 60.0

KIND_TIMER = "timer"
KIND_TEXT = "text"
KIND_CLEAR = "clear"
KINDS = (KIND_TIMER, KIND_TEXT, KIND_CLEAR)


@dataclass(frozen=True)
class DrawAction:
    """One thing to put on screen."""

    kind: str
    text: str = ""
    seconds: float = 0.0
    label: str = ""
    ttl_s: float = 0.0  # 0 = stays until cleared (timer clears itself at 0)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _clean_text(value: object, limit: int = MAX_TEXT) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def parse_action(raw: object) -> DrawAction | None:
    """Validate one action from the model; None when it is unusable."""
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("type") or raw.get("kind") or "").strip().lower()
    if kind not in KINDS:
        return None

    if kind == KIND_CLEAR:
        return DrawAction(kind=KIND_CLEAR)

    if kind == KIND_TEXT:
        text = _clean_text(raw.get("text"))
        if not text:
            return None
        ttl = raw.get("ttl_s", 0.0)
        try:
            ttl_s = _clamp(float(ttl or 0.0), 0.0, MAX_TTL)
        except (TypeError, ValueError):
            ttl_s = 0.0
        return DrawAction(kind=KIND_TEXT, text=text, ttl_s=ttl_s)

    # timer
    try:
        seconds = float(raw.get("seconds", 0) or 0)
    except (TypeError, ValueError):
        return None
    if seconds < MIN_SECONDS:
        return None
    seconds = _clamp(seconds, MIN_SECONDS, MAX_SECONDS)
    return DrawAction(
        kind=KIND_TIMER,
        seconds=seconds,
        label=_clean_text(raw.get("label"), 24),
    )


def parse_actions(raw: object) -> list[DrawAction]:
    """Validate a model-provided list; unknown/garbage entries are dropped."""
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: list[DrawAction] = []
    for item in raw:
        action = parse_action(item)
        if action is not None:
            out.append(action)
        if len(out) >= MAX_ACTIONS:
            break
    return out


def wants_clear(actions: list[DrawAction]) -> bool:
    return any(a.kind == KIND_CLEAR for a in actions)


def real_actions(actions: list[DrawAction]) -> list[DrawAction]:
    """Everything except `clear`, which is handled separately."""
    return [a for a in actions if a.kind != KIND_CLEAR]


def describe(actions: list[DrawAction]) -> str:
    """Short transcript line for what just appeared on screen."""
    parts: list[str] = []
    for action in actions:
        if action.kind == KIND_CLEAR:
            parts.append("xoá")
        elif action.kind == KIND_TIMER:
            label = action.label or "Bom"
            parts.append(f"{label} {int(action.seconds)}s")
        elif action.kind == KIND_TEXT:
            parts.append(action.text)
    return " · ".join(parts)
