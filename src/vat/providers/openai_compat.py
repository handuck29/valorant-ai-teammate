"""Client for any OpenAI-compatible endpoint: base_url + api_key is enough."""

from __future__ import annotations

import base64
import io
import json
import time
import wave
from typing import Iterator
from urllib.parse import urlsplit, urlunsplit

import httpx

from vat.providers.base import ModelCheckResult, ProviderError, ProviderStatus
from vat.types import Transcript

# Tiny white JPEG used only to check whether a model accepts image input.
_PROBE_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8l"
    "JCIfIiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/2wBDAQoLCw4NDhwQEBw7KCIo"
    "Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wAA"
    "RCAAMAAgDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAA"
    "AgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkK"
    "FhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWG"
    "h4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl"
    "5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREA"
    "AgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYk"
    "NOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE"
    "hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk"
    "5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD2aiiigAooooAKKKKACiiigD//2Q=="
)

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


def image_data_url(image_jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(image_jpeg).decode("ascii")


def attach_image(
    messages: list[dict], image_jpeg: bytes, *, detail: str = "auto"
) -> list[dict]:
    """Return a copy of `messages` with the image added to the last user turn.

    OpenAI-compatible vision models expect the last user message's `content` to
    be a list of parts: text plus `image_url` (data URL or http URL).
    """
    level = str(detail or "auto").strip().lower()
    if level not in ("auto", "low", "high"):
        level = "auto"
    part = {
        "type": "image_url",
        "image_url": {"url": image_data_url(image_jpeg), "detail": level},
    }
    out = [dict(m) for m in messages]
    for i in range(len(out) - 1, -1, -1):
        if out[i].get("role") != "user":
            continue
        content = out[i].get("content", "")
        if isinstance(content, list):
            parts = list(content)
        else:
            parts = [{"type": "text", "text": str(content)}]
        parts.append(part)
        out[i] = {"role": "user", "content": parts}
        return out
    out.append({"role": "user", "content": [part]})
    return out


def _redact(text: str, secret: str) -> str:
    """Never echo the configured API key back through an error message."""
    out = str(text or "")
    value = (secret or "").strip()
    if value:
        out = out.replace(value, "***")
    return out


def _api_error_message(exc: Exception) -> str:
    """Pull a short, readable message out of an API error; callers redact secrets."""
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            data = exc.response.json()
        except Exception:
            data = None
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or err.get("code") or ""
            elif isinstance(err, str):
                msg = err
            else:
                msg = data.get("message") or data.get("detail") or ""
            if msg:
                return " ".join(str(msg).split())[:220]
        try:
            return " ".join((exc.response.text or "").split())[:220]
        except Exception:
            return ""
    return " ".join(str(exc).split())[:220]


def _http_failure_detail(action: str, exc: Exception) -> str:
    """Vietnamese failure text that keeps the provider's own error reason."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        hint = {
            400: "yêu cầu bị từ chối (có thể sai tên model hoặc tham số)",
            401: "API key sai hoặc hết hạn",
            403: "API key không có quyền dùng endpoint/model này",
            404: "API không có endpoint hoặc model không tồn tại",
            405: "endpoint không hỗ trợ phương thức này",
            415: "API không nhận loại dữ liệu gửi lên",
            422: "dữ liệu không hợp lệ (có thể sai tên model)",
            429: "bị giới hạn tốc độ, thử lại sau",
        }.get(code, "lỗi từ API")
        api_msg = _api_error_message(exc)
        text = f"{action} thất bại ({code}): {hint}"
        if api_msg and api_msg.lower() not in hint.lower():
            text += f" — {api_msg}"
        return text
    return f"{action} thất bại: {_api_error_message(exc) or type(exc).__name__}"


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

    def chat_image(
        self,
        messages: list[dict],
        image_jpeg: bytes,
        *,
        model: str = "",
        detail: str = "auto",
        max_tokens: int = 120,
    ) -> str:
        """Send one screenshot to a vision-capable chat model."""
        self._require_key()
        if not image_jpeg:
            raise ProviderError("Không có ảnh để gửi cho model xem hình.")
        chosen = (model or "").strip() or self.chat_model
        try:
            budget = int(max_tokens)
        except (TypeError, ValueError):
            budget = 120
        budget = max(1, min(4096, budget))
        payload = attach_image(messages, image_jpeg, detail=detail)
        try:
            resp = self._client.post(
                self._url("/chat/completions"),
                headers=self._headers(),
                json={
                    "model": chosen,
                    "messages": payload,
                    "temperature": 0.4,
                    "max_tokens": budget,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            self.last_usage = data.get("usage", {}) or {}
            return data["choices"][0]["message"]["content"] or ""
        except ProviderError:
            raise
        except Exception as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (
                400,
                404,
                415,
                422,
            ):
                raise ProviderError(
                    f"Gọi model xem hình thất bại ({exc.response.status_code}): có thể model "
                    f"'{chosen}' không nhận ảnh — chọn model vision trong dashboard."
                ) from exc
            raise self._fail("Gọi model xem hình", exc) from exc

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

    # ------------------------------------------------------------------
    # Dashboard model browser: list /models and test one selected model
    # ------------------------------------------------------------------
    def list_models(self) -> list[str]:
        """Return model ids advertised by the OpenAI-compatible /models API."""
        self._require_key()
        if not self.base_url:
            raise ProviderError(
                "Chưa có Base URL. Nhập Base URL trong dashboard rồi thử lại."
            )
        try:
            resp = self._client.get(self._url("/models"), headers=self._headers())
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise ProviderError(
                    "Không đọc được danh sách model (404): API không có endpoint "
                    "/models — bạn vẫn có thể nhập tên model thủ công."
                ) from exc
            raise ProviderError(
                _redact(_http_failure_detail("Đọc danh sách model", exc), self.api_key)
            ) from exc
        except Exception as exc:
            raise ProviderError(
                _redact(
                    "Đọc danh sách model thất bại: "
                    + (_api_error_message(exc) or type(exc).__name__),
                    self.api_key,
                )
            ) from exc

        if isinstance(data, dict):
            raw = data.get("data")
            if raw is None:
                raw = data.get("models")
        else:
            raw = data
        models: set[str] = set()
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str):
                    name = item.strip()
                elif isinstance(item, dict):
                    name = str(item.get("id") or item.get("name") or "").strip()
                else:
                    name = ""
                if name:
                    models.add(name)
        return sorted(models, key=str.lower)

    @staticmethod
    def _elapsed_ms(started: float) -> int:
        return int((time.perf_counter() - started) * 1000)

    def _check_chat_model(
        self, model: str, *, image_jpeg: bytes | None = None
    ) -> str:
        messages = [{"role": "user", "content": "Chỉ trả lời đúng một từ: OK"}]
        if image_jpeg is not None:
            messages = attach_image(messages, image_jpeg, detail="low")
        resp = self._client.post(
            self._url("/chat/completions"),
            headers=self._headers(),
            json={
                "model": model,
                "messages": messages,
                "temperature": 0,
                "max_tokens": 8,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        try:
            content = data["choices"][0]["message"].get("content") or ""
        except Exception as exc:
            raise ProviderError(
                "API trả về dữ liệu không đúng chuẩn chat completions."
            ) from exc
        if isinstance(content, list):
            content = " ".join(
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict)
            )
        return str(content)

    def _check_stt_model(self, model: str) -> None:
        # 0.5s of silence is enough for the provider to validate endpoint + model.
        wav = pcm_to_wav(b"\x00\x00" * 8000)
        resp = self._client.post(
            self._url("/audio/transcriptions"),
            headers=self._headers(),
            files={"file": ("probe.wav", wav, "audio/wav")},
            data={
                "model": model,
                "language": "vi",
                "response_format": "json",
            },
        )
        resp.raise_for_status()

    def _check_tts_model(self, model: str, *, voice: str) -> None:
        with self._client.stream(
            "POST",
            self._url("/audio/speech"),
            headers=self._headers(),
            json={
                "model": model,
                "voice": voice,
                "input": "Xin chào",
                "response_format": "pcm",
            },
        ) as resp:
            resp.raise_for_status()
            ctype = (resp.headers.get("content-type") or "").lower()
            chunk = next(resp.iter_bytes(1024), b"")
        if ctype.startswith("application/json"):
            raise ProviderError(
                "API trả về JSON thay vì âm thanh — có thể sai model hoặc voice."
            )
        if not chunk:
            raise ProviderError("API trả về 200 nhưng không có dữ liệu âm thanh.")

    def check_model(
        self, model: str, *, kind: str = "chat", voice: str = ""
    ) -> ModelCheckResult:
        """Make one tiny API call to prove a model works for its role."""
        kind = (kind or "chat").strip().lower()
        labels = {"chat": "chat", "vision": "vision", "stt": "STT", "tts": "TTS"}
        if kind not in labels:
            return ModelCheckResult(False, f"Loại model không hợp lệ: {kind!r}")
        chosen = (model or "").strip()
        if not chosen:
            return ModelCheckResult(False, "Chưa chọn model để kiểm tra.")
        if not self.has_key:
            return ModelCheckResult(
                False, "Chưa có API key. Nhập Base URL + API key rồi thử lại."
            )
        if not self.base_url:
            return ModelCheckResult(
                False, "Chưa có Base URL. Nhập Base URL rồi thử lại."
            )

        action = f"Kiểm tra model {labels[kind]} '{chosen}'"
        chosen_voice = (voice or "").strip() or "alloy"
        started = time.perf_counter()
        try:
            if kind == "chat":
                self._check_chat_model(chosen)
            elif kind == "vision":
                self._check_chat_model(chosen, image_jpeg=_PROBE_JPEG)
            elif kind == "stt":
                self._check_stt_model(chosen)
            else:
                self._check_tts_model(chosen, voice=chosen_voice)
        except ProviderError as exc:
            return ModelCheckResult(
                False,
                _redact(f"{action} thất bại: {exc}", self.api_key),
                self._elapsed_ms(started),
            )
        except Exception as exc:
            detail = _redact(_http_failure_detail(action, exc), self.api_key)
            if (
                kind in ("stt", "tts")
                and isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code in (404, 405, 501)
            ):
                endpoint = (
                    "/audio/transcriptions" if kind == "stt" else "/audio/speech"
                )
                detail += f" — API có thể không hỗ trợ endpoint {endpoint}."
            elif (
                kind == "vision"
                and isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code in (400, 404, 415, 422)
            ):
                detail += " — model có thể không nhận ảnh (không phải model vision)."
            elif (
                kind == "tts"
                and isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code in (400, 404, 422)
            ):
                detail += " — kiểm tra cả tên model và Giọng nói (voice)."
            return ModelCheckResult(False, detail, self._elapsed_ms(started))

        elapsed = self._elapsed_ms(started)
        detail = {
            "chat": f"Model chat '{chosen}' phản hồi OK.",
            "vision": f"Model vision '{chosen}' đọc ảnh OK.",
            "stt": f"Model STT '{chosen}' nhận audio OK.",
            "tts": f"Model TTS '{chosen}' tạo giọng OK (voice '{chosen_voice}').",
        }[kind]
        return ModelCheckResult(True, detail, elapsed)


def messages_to_json(messages: list[dict]) -> str:
    return json.dumps(messages, ensure_ascii=False)
