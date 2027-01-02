"""Tạo giọng nói: gọi TTS của API, dự phòng sang edge-tts (miễn phí, giọng vi-VN)."""

from __future__ import annotations

import logging
from typing import Iterator

from vat import paths
from vat.deps import describe_import_failure
from vat.providers.base import Provider, ProviderError, ProviderStatus

log = logging.getLogger(__name__)

DEFAULT_LOCAL_VOICE = "vi-VN-HoaiMyNeural"
EDGE_RATE = "+8%"
EDGE_PITCH = "+0Hz"


def pick_engines(status: ProviderStatus) -> str:
    """Describe which path each speech capability will use."""
    stt = "api" if status.stt else "local"
    tts = "api" if status.tts else "local"
    return f"stt={stt}, tts={tts}"


class TTSEngine:
    def __init__(self, provider: Provider, *, voice: str = DEFAULT_LOCAL_VOICE) -> None:
        self.provider = provider
        self.voice = voice

    def speak(self, text: str) -> Iterator[bytes]:
        """Yield PCM 16-bit mono 24 kHz chunks."""
        clean = (text or "").strip()
        if not clean:
            return
        try:
            got_any = False
            for chunk in self.provider.speak(clean, voice=self.voice):
                if chunk:
                    got_any = True
                    yield chunk
            if got_any:
                return
        except ProviderError as exc:
            log.warning("TTS API lỗi, chuyển edge-tts: %s", exc)

        for chunk in _edge_speak(clean, self.voice):
            yield chunk


def ffmpeg_diagnostic() -> tuple[str | None, str]:
    """Locate ffmpeg and, when missing, explain why (for UI/diagnostics)."""
    import shutil

    try:
        found = shutil.which("ffmpeg")
    except Exception:  # noqa: BLE001 - odd PATH/OS state must not crash status
        found = None
    if found:
        return found, ""
    try:
        import imageio_ffmpeg
    except Exception as exc:  # noqa: BLE001 - optional/broken bundle component
        return None, describe_import_failure(
            "imageio-ffmpeg",
            exc,
            purpose="giải mã giọng edge-tts (ffmpeg)",
            install_hint="pip install imageio-ffmpeg",
            frozen_hint="Bản .exe thiếu hoặc không nạp được imageio-ffmpeg/ffmpeg",
        )
    try:
        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # noqa: BLE001 - bundled exe missing/blocked/failed validation
        if paths.is_frozen():
            return None, (
                "Bản .exe không chạy được ffmpeg đi kèm (có thể bị antivirus chặn "
                f"hoặc thiếu DLL). Chi tiết: {type(exc).__name__}: {exc}. "
                "Hãy tải lại MayValorant.exe; nếu vẫn lỗi, chạy "
                "MayValorant.exe --check-libs trong cmd."
            )
        return None, describe_import_failure(
            "imageio-ffmpeg",
            exc,
            purpose="giải mã giọng edge-tts (ffmpeg)",
            install_hint="pip install imageio-ffmpeg",
        )
    if not exe:
        return None, "imageio-ffmpeg không trả về đường dẫn ffmpeg."
    return str(exe), ""


def ffmpeg_path() -> str | None:
    """Locate ffmpeg: PATH first, then the copy bundled with imageio-ffmpeg.

    A packaged .exe has no ffmpeg on PATH, and requiring a separate install
    would make the free TTS fallback silently useless.
    """
    return ffmpeg_diagnostic()[0]


def _frozen_ffmpeg_guidance() -> str:
    return (
        " Hãy tải lại MayValorant.exe; nếu vẫn lỗi, chạy "
        "MayValorant.exe --check-libs trong cmd để xem chi tiết."
    )


def _edge_speak(text: str, voice: str) -> Iterator[bytes]:
    """Free fallback: edge-tts → MP3 → ffmpeg → PCM 24 kHz mono."""
    import subprocess

    try:
        import edge_tts
    except Exception as exc:
        raise ProviderError(
            describe_import_failure(
                "edge-tts",
                exc,
                purpose="giọng đọc dự phòng miễn phí",
                install_hint="pip install edge-tts",
                frozen_hint="Bản .exe thiếu hoặc không nạp được edge-tts để đọc giọng dự phòng",
            )
            if paths.is_frozen()
            else "API không có TTS và chưa cài edge-tts. Cài bằng: pip install edge-tts"
        ) from exc

    exe = ffmpeg_path()
    if not exe:
        if paths.is_frozen():
            _path, reason = ffmpeg_diagnostic()
            detail = f" Chi tiết: {reason}" if reason else ""
            raise ProviderError(
                "API không có TTS và bản .exe không chạy được ffmpeg đi kèm để "
                f"giải mã giọng edge-tts.{detail}{_frozen_ffmpeg_guidance()}"
            )
        raise ProviderError(
            "API không có TTS và không tìm thấy ffmpeg để giải mã giọng edge-tts. "
            "Cài bằng: pip install imageio-ffmpeg (hoặc cài ffmpeg vào PATH)."
        )

    import asyncio

    voiced = voice if voice.startswith("vi-VN-") else DEFAULT_LOCAL_VOICE

    async def _synthesize() -> bytes:
        comm = edge_tts.Communicate(text, voiced, rate=EDGE_RATE, pitch=EDGE_PITCH)
        audio = bytearray()
        async for event in comm.stream():
            if event.get("type") == "audio":
                audio.extend(event["data"])
        return bytes(audio)

    from vat.proc import hidden_process_kwargs

    try:
        mp3 = asyncio.run(_synthesize())
    except Exception as exc:  # noqa: BLE001 - network/TLS/edge outage
        raise ProviderError(
            "Không tạo được giọng edge-tts (kiểm tra mạng hoặc thử lại): "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    if not mp3:
        raise ProviderError(
            "edge-tts không trả về âm thanh (kiểm tra mạng rồi thử lại)."
        )
    try:
        proc = subprocess.run(
            [
                exe, "-loglevel", "error", "-i", "pipe:0",
                "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1", "-ar", "24000", "pipe:1",
            ],
            input=mp3,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            **hidden_process_kwargs(),
        )
    except Exception as exc:  # noqa: BLE001 - blocked/missing bundled exe
        guidance = _frozen_ffmpeg_guidance() if paths.is_frozen() else ""
        raise ProviderError(
            f"Không chạy được ffmpeg ({exe}) để giải mã giọng edge-tts: "
            f"{type(exc).__name__}: {exc}.{guidance}"
        ) from exc
    stdout = getattr(proc, "stdout", b"") or b""
    if stdout:
        yield stdout
        return
    rc = getattr(proc, "returncode", 0) or 0
    raw_err = getattr(proc, "stderr", b"") or b""
    if isinstance(raw_err, bytes):
        raw_err = raw_err.decode("utf-8", "replace")
    detail = str(raw_err).strip()[-300:]
    guidance = _frozen_ffmpeg_guidance() if paths.is_frozen() else ""
    raise ProviderError(
        f"ffmpeg không giải mã được giọng edge-tts (mã {rc})"
        + (f": {detail}" if detail else ".")
        + guidance
    )
