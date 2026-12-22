"""Nhận diện câu nói có phải lệnh điều khiển máy hay không (tiếng Việt/Anh).

Chỉ những cụm rõ ràng mới được nhận: "mở notepad", "gõ ...", "bấm phím ...",
"click ...", "cuộn ...", "dừng điều khiển"... Câu chiến thuật trong game như
"mở A" hay "bấm V" không bị coi là lệnh điều khiển máy.
"""

from __future__ import annotations

from dataclasses import dataclass

from vat.control.actions import APP_ALIASES
from vat.util.text import tokens


@dataclass(frozen=True)
class ControlIntent:
    kind: str  # "stop" | "enable" | "command"
    matched: str = ""
    app: str = ""


def _contains_seq(haystack: list[str], needle: list[str]) -> int:
    """Return the start index of needle in haystack, or -1."""
    n = len(needle)
    if n == 0 or n > len(haystack):
        return -1
    for i in range(len(haystack) - n + 1):
        if haystack[i : i + n] == needle:
            return i
    return -1


def _any_seq(words: list[str], patterns: list[tuple[str, ...]]) -> str:
    for pattern in patterns:
        if _contains_seq(words, list(pattern)) >= 0:
            return " ".join(pattern)
    return ""


def _open_verb_index(words: list[str]) -> int:
    for pattern in (("mo",), ("open",), ("khoi", "dong")):
        idx = _contains_seq(words, list(pattern))
        if idx >= 0:
            return idx + len(pattern)
    return -1


def _known_app_after(words: list[str], start: int) -> str:
    after = words[start : start + 6]
    for alias in sorted(APP_ALIASES, key=lambda s: -len(s.split())):
        alias_words = alias.split()
        idx = _contains_seq(after, alias_words)
        if 0 <= idx <= 4:
            return alias
    return ""


def detect_control_intent(text: str) -> ControlIntent | None:
    words = tokens(text)
    if not words:
        return None

    stop = _any_seq(
        words,
        [
            ("dung", "dieu", "khien"),
            ("dung", "lai", "dieu", "khien"),
            ("dung", "khan", "cap"),
            ("tat", "quyen", "dieu", "khien"),
            ("tat", "dieu", "khien"),
            ("tat", "quyen", "may"),
            ("ngung", "dieu", "khien"),
            ("huy", "lenh", "dieu", "khien"),
            ("stop", "control"),
            ("stop", "now"),
            ("emergency", "stop"),
            ("stop", "dung", "lai"),
            ("may", "dung", "lai"),
            ("dung", "lai", "ngay"),
        ],
    )
    if stop:
        return ControlIntent("stop", stop)

    enable = _any_seq(
        words,
        [
            ("bat", "quyen", "dieu", "khien"),
            ("bat", "dieu", "khien"),
            ("bat", "quyen", "may"),
            ("cho", "may", "dieu", "khien"),
            ("cho", "phep", "dieu", "khien"),
            ("enable", "control"),
            ("allow", "control"),
        ],
    )
    if enable:
        return ControlIntent("enable", enable)

    # Mở app/trang web.
    after_open = _open_verb_index(words)
    if after_open >= 0:
        app = _known_app_after(words, after_open)
        if app:
            return ControlIntent("command", "open_app", app)
        after = words[after_open : after_open + 4]
        if any(
            token in after
            for token in (
                "trang", "web", "link", "url", "website", "http", "https", "www",
                "google", "facebook", "youtube",
            )
        ):
            return ControlIntent("command", "open_url")
        if any(
            token in after[:3] for token in ("ung", "dung", "app", "application", "chuong", "trinh")
        ):
            return ControlIntent("command", "open_app", " ".join(words[after_open : after_open + 3]))

    command = _any_seq(
        words,
        [
            ("go",),
            ("go", "chu"),
            ("go", "van", "ban"),
            ("nhap", "chu"),
            ("nhap", "van", "ban"),
            ("dan", "chu"),
            ("viet", "chu"),
            ("type",),
            ("bam", "phim"),
            ("nhan", "phim"),
            ("to", "hop", "phim"),
            ("bam", "to", "hop"),
            ("nhan", "to", "hop"),
            ("hotkey",),
            ("press", "keys"),
            ("click",),
            ("click", "chuot"),
            ("bam", "chuot"),
            ("nhap", "chuot"),
            ("cuon",),
            ("cuon", "chuot"),
            ("scroll",),
            ("di", "chuyen", "chuot"),
            ("move", "mouse"),
        ],
    )
    if command:
        return ControlIntent("command", command)
    return None
