"""Phần nối runtime dùng được ngoài Windows: PCM cho STT, barge-in, worker TTS."""

from __future__ import annotations

import threading
from typing import Callable, Iterator

import numpy as np

from vat.audio.player import VoicePlayer

SAMPLE_RATE = 16000


def to_pcm16(samples: np.ndarray) -> bytes:
    """Convert float [-1, 1] mono to signed 16-bit little-endian PCM bytes."""
    data = np.asarray(samples, dtype=np.float32).ravel()
    if data.size == 0:
        return b""
    scaled = np.clip(data * 32767.0, -32768.0, 32767.0).astype("<i2")
    return scaled.tobytes()


def voice_over_may(
    *,
    mic_energy: float,
    loop_energy: float,
    echo_active: bool,
    floor: float,
    speaker_mode: bool = False,
) -> bool:
    """Is a human talking over May right now?

    - Mic: while May is speaking the mic also carries her own echo, so ignore it
      then (the echo guard protects the transcript; barge-in uses the cable and
      a higher bar on the mic once TTS has started).
    - Loopback (teammates through the game): in cable mode it never carries
      May's voice, so it is always a valid barge-in source.
    - Speaker mode (net cafe): loopback *does* carry May and is ignored by the
      caller while she speaks; a loud close-talk mic can still interrupt her.
    """
    if loop_energy > max(floor * 6.0, 0.02):
        return True
    if speaker_mode and mic_energy > max(floor * 16.0, 0.08):
        return True
    if not echo_active and mic_energy > max(floor * 3.0, 0.015):
        return True
    return False


class BargeIn:
    """Track how long the user has been talking over May; fire once past the threshold."""

    def __init__(self, threshold_s: float = 0.3) -> None:
        self.threshold_s = threshold_s
        self._held = 0.0

    def reset(self) -> None:
        self._held = 0.0

    def push(self, *, speaking: bool, voice: bool, dt: float) -> bool:
        if not speaking or not voice:
            self._held = 0.0
            return False
        self._held += max(dt, 0.0)
        if self._held >= self.threshold_s:
            self._held = 0.0
            return True
        return False


class TTSWorker:
    """Synthesise May's line on a background thread while the audio loop keeps running.

    The audio loop must never block on an HTTP TTS call; it keeps reading the mic
    and cable so the user's voice is forwarded without gaps.
    """

    def __init__(
        self,
        tts,
        player: VoicePlayer,
        *,
        on_started: Callable[[], None] | None = None,
        on_failed: Callable[[str], None] | None = None,
    ) -> None:
        self.tts = tts
        self.player = player
        self.on_started = on_started
        self.on_failed = on_failed
        self._pending: list[str] = []
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._gen = 0

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.alive:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="vat-tts", daemon=True)
        self._thread.start()

    def submit(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        with self._lock:
            self._pending.append((self._gen, clean))
        self._wake.set()

    def cancel(self) -> None:
        """Barge-in: drop everything queued and what is currently being spoken."""
        with self._lock:
            self._gen += 1
            self._pending.clear()
        self.player.stop()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self.cancel()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            item = self._next()
            if item is None:
                self._wake.wait(timeout=0.05)
                self._wake.clear()
                continue
            gen, text = item
            try:
                audio = b"".join(self.tts.speak(text))
            except Exception as exc:  # noqa: BLE001 - a failed TTS must not kill the worker
                self._report(exc)
                continue
            with self._lock:
                stale = gen != self._gen
            if stale or not audio:
                continue
            if self.on_started is not None:
                self.on_started()
            self.player.enqueue_pcm16(audio, src_rate=24000)

    def _next(self):
        with self._lock:
            if self._pending:
                return self._pending.pop(0)
        return None

    def _report(self, exc: Exception) -> None:
        if self.on_failed is not None:
            self.on_failed(str(exc))
