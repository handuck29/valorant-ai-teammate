"""Quy tắc cứng: mọi câu trả lời cho câu hỏi danh tính phải tự nhận là AI."""

from __future__ import annotations

from vat.util.text import tokens

SAFE_IDENTITY_LINE = "Mình là {name}, AI nói qua mic."

_IDENTITY_TOKENS: list[list[str]] = [
    ["may", "la", "ai"],
    ["la", "ai", "day"],
    ["may", "la", "bot"],
    ["bot", "a"],
    ["may", "co", "phai", "nguoi"],
    ["may", "la", "nguoi"],
    ["nguoi", "that", "khong"],
    ["may", "la", "nguoi", "a"],
    ["la", "ai", "the"],
    ["la", "ai", "vay"],
]

_DENIAL_PATTERNS: list[list[str]] = [
    ["nguoi", "that"],
    ["tao", "la", "nguoi"],
    ["minh", "la", "nguoi"],
    ["khong", "phai", "ai"],
    ["toi", "la", "nguoi"],
]


def _contains_seq(haystack: list[str], needle: list[str]) -> bool:
    n = len(needle)
    if n == 0 or n > len(haystack):
        return False
    for i in range(len(haystack) - n + 1):
        if haystack[i : i + n] == needle:
            return True
    return False


def is_identity_question(text: str) -> bool:
    words = tokens(text)
    return any(_contains_seq(words, pat) for pat in _IDENTITY_TOKENS)


def enforce_identity(reply: str, *, is_question: bool, ai_name: str) -> str:
    """Make sure an identity answer discloses being an AI."""
    if not is_question:
        return reply

    name = ai_name.strip() or "May"
    safe = SAFE_IDENTITY_LINE.format(name=name)
    words = tokens(reply)

    if _contains_seq(words, [name.lower(), "ai"]) or (
        name.lower() in words and "ai" in words
    ):
        return reply

    if any(_contains_seq(words, pat) for pat in _DENIAL_PATTERNS):
        return safe

    if not reply.strip():
        return safe
    return f"{safe} {reply}"
