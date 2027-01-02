"""Provider contract shared by every backend."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, Protocol

from vat.types import Transcript


class ProviderError(Exception):
    """Any provider failure, already worded for a Vietnamese-speaking user."""


@dataclass
class ProviderStatus:
    chat: bool = False
    stt: bool = False
    tts: bool = False
    models: list[str] = field(default_factory=list)
    detail: str = ""


@dataclass
class ModelCheckResult:
    """Result of a tiny live API call against one selected model."""

    ok: bool
    detail: str = ""
    latency_ms: int = 0


class Provider(Protocol):
    def check(self) -> ProviderStatus: ...

    def transcribe(
        self, pcm: bytes, *, language: str = "vi", prompt: str = ""
    ) -> Transcript: ...

    def chat(self, messages: list[dict]) -> str: ...

    def chat_image(
        self,
        messages: list[dict],
        image_jpeg: bytes,
        *,
        model: str = "",
        detail: str = "auto",
        max_tokens: int = 120,
    ) -> str: ...

    def speak(self, text: str, *, voice: str) -> Iterator[bytes]: ...
