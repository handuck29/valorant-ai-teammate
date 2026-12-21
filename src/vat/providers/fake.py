"""In-memory provider for tests and for running the pipeline with no API key."""

from __future__ import annotations

from typing import Iterator

from vat.providers.base import ProviderStatus
from vat.types import Transcript


class FakeProvider:
    def __init__(
        self,
        transcript: str = "",
        reply: str = "",
        pcm: bytes = b"",
        status: ProviderStatus | None = None,
    ) -> None:
        self.transcript = transcript
        self.reply = reply
        self.pcm = pcm
        self.status = status or ProviderStatus(True, True, True, [], "fake")
        self.calls: list[str] = []
        self.last_messages: list[dict] = []

    def check(self) -> ProviderStatus:
        self.calls.append("check")
        return self.status

    def transcribe(self, pcm: bytes, *, language: str = "vi", prompt: str = "") -> Transcript:
        self.calls.append("transcribe")
        return Transcript(text=self.transcript, language=language, source="fake")

    def chat(self, messages: list[dict]) -> str:
        self.calls.append("chat")
        self.last_messages = messages
        return self.reply

    def speak(self, text: str, *, voice: str) -> Iterator[bytes]:
        self.calls.append("speak")
        if self.pcm:
            yield self.pcm
