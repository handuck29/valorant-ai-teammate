"""Tên gọi: quyết định xem một câu nói có gọi May không."""

from __future__ import annotations

from dataclasses import dataclass

from vat.config import MayConfig
from vat.util.text import tokens

# Từ đi kèm khiến "may" là "may mắn", không phải tên gọi.
NEGATIVE_FOLLOWERS: set[str] = {"man", "va", "ao", "rui", "ma"}

IDENTITY_PATTERNS: list[tuple[str, ...]] = [
    ("may", "la", "ai"),
    ("la", "ai", "day"),
    ("may", "la", "bot"),
    ("bot", "a"),
    ("may", "co", "phai", "nguoi"),
    ("may", "la", "nguoi"),
    ("nguoi", "that", "khong"),
    ("may", "la", "nguoi", "a"),
    ("la", "ai", "the"),
    ("la", "ai", "vay"),
]


@dataclass(frozen=True)
class GateResult:
    triggered: bool
    reason: str = "none"


def _contains_seq(haystack: list[str], needle: list[str]) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    n = len(needle)
    for i in range(len(haystack) - n + 1):
        if haystack[i : i + n] == needle:
            return True
    return False


def _matches_name(haystack: list[str], name_tokens: list[str]) -> bool:
    """Match a name sequence, rejecting 'may mắn' style false positives."""
    n = len(name_tokens)
    if n == 0:
        return False
    for i in range(len(haystack) - n + 1):
        if haystack[i : i + n] != name_tokens:
            continue
        after_idx = i + n
        if after_idx < len(haystack) and haystack[after_idx] in NEGATIVE_FOLLOWERS:
            continue
        return True
    return False


class Gate:
    """Check whether an utterance addresses May by any of her names."""

    def __init__(self, may: MayConfig) -> None:
        self.may = may
        self._agent_tokens: list[str] = []
        self._nickname_tokens: list[str] = []
        self._teammate_tokens: list[list[str]] = []
        self._teammate_entries: list[tuple[str, list[str]]] = []
        self._refresh()

    def _refresh(self) -> None:
        self._agent_tokens = tokens(self.may.agent)
        self._nickname_tokens = tokens(self.may.nickname)
        self._teammate_entries = []
        for name in self.may.teammates:
            name_tokens = tokens(name)
            if name_tokens:
                self._teammate_entries.append((str(name).strip(), name_tokens))
        self._teammate_tokens = [t for _, t in self._teammate_entries]

    def set_context(
        self,
        *,
        agent: str | None = None,
        nickname: str | None = None,
        teammates: list[str] | None = None,
    ) -> None:
        if agent is not None:
            self.may.agent = agent
        if nickname is not None:
            self.may.nickname = nickname
        if teammates is not None:
            self.may.teammates = list(teammates)
        self._refresh()

    def teammate_in(self, text: str) -> str | None:
        """Return which configured teammate name appears in an utterance."""
        words = tokens(text)
        for name, mate_tokens in self._teammate_entries:
            if _matches_name(words, mate_tokens):
                return name
        return None

    def check(self, text: str) -> GateResult:
        words = tokens(text)

        for pattern in IDENTITY_PATTERNS:
            if _contains_seq(words, list(pattern)):
                return GateResult(True, "identity")

        own = tokens(self.may.name)
        if _matches_name(words, own):
            return GateResult(True, "name")
        for variant in self.may.variants:
            if _matches_name(words, tokens(variant)):
                return GateResult(True, "name")

        if self._agent_tokens and _matches_name(words, self._agent_tokens):
            return GateResult(True, "agent")
        if self._nickname_tokens and _matches_name(words, self._nickname_tokens):
            return GateResult(True, "nickname")
        for mate in self._teammate_tokens:
            if _matches_name(words, mate):
                return GateResult(True, "teammate")

        return GateResult(False, "none")
