"""Tạo giọng nói: gọi TTS của API, dự phòng sang edge-tts (miễn phí, giọng vi-VN)."""

from __future__ import annotations

import logging
from typing import Iterator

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


def ffmpeg_path() -> str | None:
    """Locate ffmpeg: PATH first, then the copy bundled with imageio-ffmpeg.

    A packaged .exe has no ffmpeg on PATH, and requiring a separate install
    would make the free TTS fallback silently useless.
    """
    import shutil

    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _edge_speak(text: str, voice: str) -> Iterator[bytes]:
    """Free fallback: edge-tts → MP3 → ffmpeg → PCM 24 kHz mono."""
    import subprocess

    try:
        import edge_tts
    except Exception as exc:
        raise ProviderError(
            "API không có TTS và chưa cài edge-tts. Cài bằng: pip install edge-tts"
        ) from exc

    exe = ffmpeg_path()
    if not exe:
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

    mp3 = asyncio.run(_synthesize())
    if not mp3:
        return
    proc = subprocess.run(
        [
            exe, "-loglevel", "error", "-i", "pipe:0",
            "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1", "-ar", "24000", "pipe:1",
        ],
        input=mp3,
        stdout=subprocess.PIPE,
        check=False,
        **hidden_process_kwargs(),
    )
    if proc.stdout:
        yield proc.stdout
