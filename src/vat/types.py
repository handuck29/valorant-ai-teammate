"""Shared value types passed between pipeline stages."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Transcript:
    """One recognised utterance."""

    text: str
    language: str = "vi"
    no_speech_prob: float = 0.0
    source: str = "loopback"


@dataclass(frozen=True)
class Reply:
    """What May decided to say, if anything."""

    say: str
    should_speak: bool = True
    reason: str = ""
    draw: tuple = ()  # DrawAction list to put on screen (validated)
