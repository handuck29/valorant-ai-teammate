"""Lệnh "nói với đội …" → May dịch thành một câu tiếng Anh ngắn.

Chỉ kích hoạt khi người chơi gọi May và nói rõ "nói/nhắn/báo với đội"; các câu
trả lời bình thường vẫn giữ tiếng Việt.
"""

from __future__ import annotations

from dataclasses import dataclass

from vat.util.text import tokens

RELAY_EMPTY_REPLY = (
    "Bạn muốn May nói gì với đội? Nói 'May ơi nói với đội …' nhé."
)

# Cụm ra lệnh nhắn đội, đã bỏ dấu. Xếp dài trước khi dò để lấy cụm cụ thể nhất.
RELAY_PATTERNS: list[tuple[str, ...]] = [
    ("noi", "voi", "doi"),
    ("noi", "cho", "doi"),
    ("noi", "voi", "team"),
    ("noi", "cho", "team"),
    ("nhan", "voi", "doi"),
    ("nhan", "cho", "doi"),
    ("nhan", "voi", "team"),
    ("nhan", "cho", "team"),
    ("nhan", "doi"),
    ("nhan", "team"),
    ("bao", "voi", "doi"),
    ("bao", "cho", "doi"),
    ("bao", "voi", "team"),
    ("bao", "cho", "team"),
    ("bao", "doi"),
    ("bao", "team"),
    ("tell", "the", "team"),
    ("tell", "team"),
    ("say", "to", "team"),
    ("say", "to", "the", "team"),
    ("message", "the", "team"),
    ("message", "team"),
]

# Từ đệm ở hai đầu nội dung, không tính là nội dung cần nhắn. Giữ "đó"
# ("ở đó") và "đi" ở giữa câu ("đi A") vì chúng mang nghĩa.
_LEADING_FILLER = {"la", "rang", "roi", "nhe", "nha", "ak", "vay", "oi"}
_TRAILING_FILLER = {"roi", "nhe", "nha", "ak", "vay", "di", "nao"}


@dataclass(frozen=True)
class RelayCommand:
    """One explicit request to relay a line to the team."""

    content: str = ""
    matched: tuple[str, ...] = ()

    @property
    def has_content(self) -> bool:
        return bool(self.content)


def _find(words: list[str]) -> tuple[tuple[str, ...], int] | None:
    for pattern in sorted(RELAY_PATTERNS, key=len, reverse=True):
        n = len(pattern)
        if n == 0 or n > len(words):
            continue
        for i in range(len(words) - n + 1):
            if tuple(words[i : i + n]) == pattern:
                return pattern, i + n
    return None


def _content_after(words: list[str], start: int) -> str:
    rest = list(words[start:])
    while rest and rest[0] in _LEADING_FILLER:
        rest.pop(0)
    while rest and rest[-1] in _TRAILING_FILLER:
        rest.pop()
    return " ".join(rest)


def detect_relay_command(text: str) -> RelayCommand | None:
    """Return the relay request (with its content words), or None for normal talk."""
    words = tokens(text)
    if not words:
        return None
    found = _find(words)
    if found is None:
        return None
    pattern, end = found
    return RelayCommand(content=_content_after(words, end), matched=pattern)
