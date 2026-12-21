"""Client for any OpenAI-compatible endpoint: base_url + api_key is enough."""

from __future__ import annotations

import io
import json
import wave
from typing import Iterator
from urllib.parse import urlsplit, urlunsplit

import httpx

from vat.providers.base import ProviderError, ProviderStatus
from vat.types import Transcript

_SUFFIXES = (
    "/chat/completions",
    "/audio/transcriptions",
    "/audio/speech",
    "/audio/translations",
    "/models",
)


def normalize_base_url(url: str) -> str:
    """Accept the many shapes people paste and return a clean API root."""
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw

    parts = urlsplit(raw)
    path = parts.path.rstrip("/")
    for suffix in _SUFFIXES:
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break
    path = path.rstrip("/")

    if path and not any(seg.startswith("v") and seg[1:].isdigit() for seg in path.split("/")):
        path = path + "/v1"
    elif not path:
        path = "/v1"

    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def pcm_to_wav(pcm: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Wrap raw 16-bit mono PCM in a RIFF header for upload."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


class OpenAICompatProvider:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        chat_model: str,
        stt_model: str,
        tts_model: str,
        timeout_s: float = 20.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self.api_key = (api_key or "").strip()
        self.chat_model = chat_model
        self.stt_model = stt_model
        self.tts_model = tts_model
        self._client = client or httpx.Client(timeout=timeout_s)
        self.last_usage: dict = {}

    @property
    def has_key(self) -> bool:
        return bool(self.api_key)

    def _require_key(self) -> None:
        if not self.has_key:
            raise ProviderError(
                "Chưa có API key. Nhập Base URL + API key trong dashboard "
                "(hoặc đặt biến môi trường VAT_API_KEY) rồi bấm Lưu."
            )

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _fail(self, action: str, exc: Exception) -> ProviderError:
        if isinstance(exc, httpx.HTTPStatusError):
            code = exc.response.status_code
            hint = {
                401: "API key sai hoặc hết hạn",
                403: "API key không có quyền dùng endpoint này",
                404: "API không có endpoint này",
                429: "Bị giới hạn tốc độ, thử lại sau",
            }.get(code, "lỗi từ API")
            return ProviderError(f"{action} thất bại ({code}): {hint}")
        return ProviderError(f"{action} thất bại: {exc}")

    def check(self) -> ProviderStatus:
        models: list[str] = []
        chat = False
        if not self.has_key:
            return ProviderStatus(
                chat=False, stt=False, tts=False, models=[], detail="chưa có API key"
            )
        try:
            resp = self._client.get(self._url("/models"), headers=self._headers())
            resp.raise_for_status()
            data = resp.json()
            models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
            chat = True
        except Exception:
            chat = False

        return ProviderStatus(
            chat=chat,
            stt=self._probe("/audio/transcriptions"),
            tts=self._probe("/audio/speech"),
            models=models,
            detail=f"{len(models)} model" if models else "không đọc được danh sách model",
        )

    def _probe(self, path: str) -> bool:
        try:
            resp = self._client.post(self._url(path), headers=self._headers(), json={})
        except Exception:
            return False
        return resp.status_code not in (404, 405, 501)

    def chat(self, messages: list[dict]) -> str:
        self._require_key()
        try:
            resp = self._client.post(
                self._url("/chat/completions"),
                headers=self._headers(),
                json={
                    "model": self.chat_model,
                    "messages": messages,
                    "temperature": 0.8,
                    "max_tokens": 120,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            self.last_usage = data.get("usage", {}) or {}
            return data["choices"][0]["message"]["content"] or ""
        except Exception as exc:
            raise self._fail("Gọi chat", exc) from exc

    def transcribe(
        self, pcm: bytes, *, language: str = "vi", prompt: str = ""
    ) -> Transcript:
        self._require_key()
        wav = pcm_to_wav(pcm)
        try:
            resp = self._client.post(
                self._url("/audio/transcriptions"),
                headers=self._headers(),
                files={"file": ("audio.wav", wav, "audio/wav")},
                data={
                    "model": self.stt_model,
                    "language": language,
                    "response_format": "json",
                    "prompt": prompt,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return Transcript(
                text=(data.get("text") or "").strip(),
                language=data.get("language", language),
                no_speech_prob=float(data.get("no_speech_prob", 0.0) or 0.0),
            )
        except Exception as exc:
            raise self._fail("Nhận giọng nói", exc) from exc

    def speak(self, text: str, *, voice: str) -> Iterator[bytes]:
        if not text.strip():
            return
        self._require_key()
        try:
            with self._client.stream(
                "POST",
                self._url("/audio/speech"),
                headers=self._headers(),
                json={
                    "model": self.tts_model,
                    "voice": voice,
                    "input": text,
                    "response_format": "pcm",
                },
            ) as resp:
                resp.raise_for_status()
                for chunk in resp.iter_bytes(4096):
                    if chunk:
                        yield chunk
        except ProviderError:
            raise
        except Exception as exc:
            raise self._fail("Tạo giọng nói", exc) from exc


def messages_to_json(messages: list[dict]) -> str:
    return json.dumps(messages, ensure_ascii=False)
