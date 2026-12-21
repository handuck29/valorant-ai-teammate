"""Nhận giọng nói: gọi provider, lọc hallucination, dự phòng khi API thiếu endpoint."""

from __future__ import annotations

import logging
from typing import Callable

from vat.providers.base import Provider, ProviderError
from vat.types import Transcript
from vat.util.text import clean_for_speech, strip_diacritics

log = logging.getLogger(__name__)

HALLUCINATION_PATTERNS: tuple[str, ...] = (
    "ghiền mì gõ",
    "hãy subscribe",
    "thanks for watching",
    "cảm ơn các bạn đã theo dõi",
    "đăng ký kênh",
    "like và subscribe",
    "hãy đăng ký",
)

NO_SPEECH_THRESHOLD = 0.6

# Từ vựng game giúp STT nghe đúng tên map/agent.
STT_PROMPT = (
    "Valorant, May, Jett, Reyna, Sage, Omen, Raze, Sova, Cypher, Killjoy, "
    "Ascent, Bind, Haven, Split, Lotus, Sunset, Icebox, Breeze, "
    "site A, site B, mid, rotate, eco, clutch, peek, hold, save, spike."
)


class STTEngine:
    def __init__(
        self,
        provider: Provider,
        *,
        prompt: str = STT_PROMPT,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.provider = provider
        self.prompt = prompt
        self.on_error = on_error

    def transcribe(self, pcm: bytes, *, source: str, language: str = "vi") -> Transcript | None:
        """Speech to text. Returns None for empty audio or known hallucinations."""
        if not pcm:
            return None
        try:
            transcript = self.provider.transcribe(pcm, language=language, prompt=self.prompt)
        except ProviderError as exc:
            log.warning("STT API lỗi, chuyển dự phòng cục bộ: %s", exc)
            return self._local(pcm, source=source, language=language)

        return self._accept(transcript, source=source)

    def _accept(self, transcript: Transcript, *, source: str) -> Transcript | None:
        text = clean_for_speech(transcript.text or "")
        if not text:
            return None
        if transcript.no_speech_prob > NO_SPEECH_THRESHOLD:
            return None
        flat = strip_diacritics(text).lower()
        if any(strip_diacritics(p).lower() in flat for p in HALLUCINATION_PATTERNS):
            log.info("Bỏ câu hallucination: %r", text)
            return None
        return Transcript(
            text=text,
            language=transcript.language,
            no_speech_prob=transcript.no_speech_prob,
            source=source,
        )

    def _local(self, pcm: bytes, *, source: str, language: str) -> Transcript | None:
        try:
            text = _local_transcribe(pcm, language=language)
        except Exception as exc:  # noqa: BLE001 - fallback must never crash the loop
            log.warning("STT cục bộ không khả dụng: %s", exc)
            if self.on_error is not None:
                self.on_error(
                    "Không nghe được: API thiếu STT và bản cục bộ lỗi "
                    f"({exc}). Cài: pip install faster-whisper"
                )
            return None
        return self._accept(Transcript(text=text, language=language, source=source), source=source)


def _local_transcribe(pcm: bytes, *, language: str = "vi") -> str:
    """Offline fallback via faster-whisper, installed separately."""
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        raise ProviderError(
            "API không có STT và máy chưa cài faster-whisper. "
            "Cài bằng: pip install faster-whisper"
        ) from exc

    import numpy as np

    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    model = WhisperModel("small", device="cpu", compute_type="int8")
    segments, _info = model.transcribe(audio, language=language, vad_filter=True)
    return " ".join(seg.text.strip() for seg in segments).strip()
