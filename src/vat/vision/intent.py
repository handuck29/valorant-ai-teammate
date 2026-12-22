"""Nhận diện lệnh xem màn hình trong câu người chơi gọi May.

Chỉ chạy sau khi câu đã qua gate (có gọi tên May) và không phải lệnh nhắn đội.
Thuần chuỗi, không cần Windows/API nên test được mọi nơi.
"""

from __future__ import annotations

from dataclasses import dataclass

from vat.util.text import tokens

KIND_DESCRIBE = "describe"
KIND_TRANSLATE = "translate"
KIND_READ_CHAT = "read_chat"

# Cụm nói về màn hình nói chung (kể cả "xem mày hình" do STT nghe nhầm).
SCREEN_PATTERNS: list[tuple[str, ...]] = [
    ("man", "hinh"),
    ("xem", "may", "hinh"),
    ("xem", "hinh"),
    ("man", "hinh", "co", "gi"),
    ("tren", "man", "hinh"),
]

# Cụm hỏi/đọc chat chữ của đội trên màn hình.
CHAT_PATTERNS: list[tuple[str, ...]] = [
    ("doi", "nhan", "gi"),
    ("doi", "nhan", "gi", "khong"),
    ("co", "ai", "nhan", "gi"),
    ("ai", "nhan", "gi"),
    ("tin", "nhan", "gi"),
    ("co", "tin", "nhan", "gi"),
    ("doi", "chat", "gi"),
    ("doi", "chat", "gium"),
    ("doi", "chat"),
    ("chat", "gi"),
    ("chat", "noi", "gi"),
    ("doc", "chat"),
    ("xem", "chat"),
    ("doc", "tin", "nhan"),
]

TRANSLATE_WORDS = {"dich", "translate"}


@dataclass(frozen=True)
class ScreenIntent:
    """One on-demand screen request found in an utterance."""

    kind: str = KIND_DESCRIBE
    matched: tuple[str, ...] = ()


def _contains(haystack: list[str], needle: tuple[str, ...]) -> bool:
    n = len(needle)
    if n == 0 or n > len(haystack):
        return False
    for i in range(len(haystack) - n + 1):
        if tuple(haystack[i : i + n]) == needle:
            return True
    return False


def _find(patterns: list[tuple[str, ...]], words: list[str]) -> tuple[str, ...] | None:
    # Longest pattern first so the recorded match is the most specific one.
    for pattern in sorted(patterns, key=len, reverse=True):
        if _contains(words, pattern):
            return pattern
    return None


def detect_screen_intent(text: str) -> ScreenIntent | None:
    """Return what kind of screen request this is, or None for normal chatter."""
    words = tokens(text)
    if not words:
        return None

    chat = _find(CHAT_PATTERNS, words)
    screen = _find(SCREEN_PATTERNS, words)
    if chat is None and screen is None:
        # English fallback for "what's on screen" style requests.
        if _contains(words, ("translate",)) and any(
            w in {"screen", "text", "chat"} for w in words
        ):
            return ScreenIntent(kind=KIND_TRANSLATE, matched=("translate",))
        if _contains(words, ("screen",)) and any(
            w in {"xem", "see", "what", "read", "describe", "dich", "translate"}
            for w in words
        ):
            return ScreenIntent(kind=KIND_DESCRIBE, matched=("screen",))
        return None

    translate = any(w in TRANSLATE_WORDS for w in words)
    if chat is not None:
        kind = KIND_TRANSLATE if translate else KIND_READ_CHAT
        return ScreenIntent(kind=kind, matched=chat)
    assert screen is not None
    if translate:
        return ScreenIntent(kind=KIND_TRANSLATE, matched=screen)
    return ScreenIntent(kind=KIND_DESCRIBE, matched=screen)
