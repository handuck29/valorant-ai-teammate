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
        image_reply: str | None = None,
        image_error: Exception | None = None,
        image_replies: list[str] | None = None,
    ) -> None:
        self.transcript = transcript
        self.reply = reply
        self.pcm = pcm
        self.status = status or ProviderStatus(True, True, True, [], "fake")
        self.image_reply = image_reply
        self.image_error = image_error
        self.image_replies = list(image_replies) if image_replies else []
        self.calls: list[str] = []
        self.last_messages: list[dict] = []
        self.image_calls: list[dict] = []
        self.last_image: bytes | None = None
        self.last_image_messages: list[dict] = []
        self.last_image_model: str = ""
        self.last_image_detail: str = ""
        self.last_image_max_tokens: int = 0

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

    def chat_image(
        self,
        messages: list[dict],
        image_jpeg: bytes,
        *,
        model: str = "",
        detail: str = "auto",
        max_tokens: int = 120,
    ) -> str:
        self.calls.append("chat_image")
        self.image_calls.append(
            {
                "messages": messages,
                "image": image_jpeg,
                "model": model,
                "detail": detail,
                "max_tokens": max_tokens,
            }
        )
        self.last_image = image_jpeg
        self.last_image_messages = messages
        self.last_image_model = model
        self.last_image_detail = detail
        self.last_image_max_tokens = max_tokens
        if self.image_error is not None:
            raise self.image_error
        if self.image_replies:
            return self.image_replies.pop(0)
        return self.reply if self.image_reply is None else self.image_reply

    def speak(self, text: str, *, voice: str) -> Iterator[bytes]:
        self.calls.append("speak")
        if self.pcm:
            yield self.pcm
