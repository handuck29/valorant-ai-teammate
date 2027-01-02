"""Nhận giọng nói: gọi provider, lọc hallucination, dự phòng khi API thiếu endpoint."""

from __future__ import annotations

import logging
from typing import Callable

from vat import paths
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
        on_recovered: Callable[[], None] | None = None,
    ) -> None:
        self.provider = provider
        self.prompt = prompt
        self.on_error = on_error
        self.on_recovered = on_recovered
        self._last_error = ""

    def transcribe(self, pcm: bytes, *, source: str, language: str = "vi") -> Transcript | None:
        """Speech to text. Returns None for empty audio or known hallucinations."""
        if not pcm:
            return None
        try:
            transcript = self.provider.transcribe(pcm, language=language, prompt=self.prompt)
        except ProviderError as exc:
            log.warning("STT API lỗi, chuyển dự phòng cục bộ: %s", exc)
            return self._local(pcm, source=source, language=language, api_error=exc)

        self._note_ok()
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

    def _local(
        self,
        pcm: bytes,
        *,
        source: str,
        language: str,
        api_error: Exception | None = None,
    ) -> Transcript | None:
        try:
            text = _local_transcribe(pcm, language=language)
        except Exception as exc:  # noqa: BLE001 - fallback must never crash the loop
            log.warning("STT cục bộ không khả dụng: %s", exc)
            self._note_error(_stt_failure_message(exc, api_error=api_error))
            return None
        self._note_ok()
        return self._accept(Transcript(text=text, language=language, source=source), source=source)

    def _note_error(self, message: str) -> None:
        # One row per failure streak, not one per utterance (game audio keeps
        # triggering VAD, so a missing STT used to spam the dashboard forever).
        if message == self._last_error:
            return
        self._last_error = message
        if self.on_error is not None:
            self.on_error(message)

    def _note_ok(self) -> None:
        if not self._last_error:
            return
        self._last_error = ""
        if self.on_recovered is not None:
            self.on_recovered()


def _stt_failure_message(exc: Exception, *, api_error: Exception | None = None) -> str:
    if paths.is_frozen():
        api = f" ({api_error})" if api_error is not None else ""
        return (
            f"Không nghe được: API chưa nhận giọng nói{api} và bản .exe không kèm "
            "faster-whisper. Hãy nhập API key hoặc dùng provider có STT "
            f"(vd OpenAI, Groq). Chi tiết: {exc}"
        )
    return (
        "Không nghe được: API thiếu STT và bản cục bộ lỗi "
        f"({exc}). Cài: pip install faster-whisper"
    )


def _local_transcribe(pcm: bytes, *, language: str = "vi") -> str:
    """Offline fallback via faster-whisper, installed separately."""
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        if paths.is_frozen():
            raise ProviderError(
                "Bản .exe không kèm faster-whisper để nhận giọng nói cục bộ"
            ) from exc
        raise ProviderError(
            "API không có STT và máy chưa cài faster-whisper. "
            "Cài bằng: pip install faster-whisper"
        ) from exc

    import numpy as np

    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    model = WhisperModel("small", device="cpu", compute_type="int8")
    segments, _info = model.transcribe(audio, language=language, vad_filter=True)
    return " ".join(seg.text.strip() for seg in segments).strip()
