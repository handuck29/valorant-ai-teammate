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
    - Loopback (teammates through the game): in cable mode without monitor it
      never carries May's voice, so it is always a valid barge-in source. When
      the loopback also carries May (speaker mode / cable monitor), the caller
      zeroes `loop_energy` while she talks; a loud close-talk mic can still
      interrupt her.
    """
    if loop_energy > max(floor * 6.0, 0.02):
        return True
    if speaker_mode and mic_energy > max(floor * 16.0, 0.08):
        return True
    if not echo_active and mic_energy > max(floor * 3.0, 0.015):
        return True
    return False


def loopback_carries_may(*, cable_mode: bool, monitor_cable: bool) -> bool:
    """Does the game loopback also contain May's own voice?

    In speaker mode the loopback records the default output, so yes. In cable
    mode it only happens when `monitor_cable` plays May's voice to the headset.
    """
    return (not cable_mode) or bool(monitor_cable)


def route_audio_block(
    *,
    cable_mode: bool,
    out,
    monitor,
    mixer,
    mic_pcm,
    voice_chunk,
    bypass: bool,
    resample_to: Callable[..., object],
) -> None:
    """Write one 20 ms block: mic+TTS to the cable, TTS to the headset monitor.

    Speaker mode never writes the mic anywhere (it would loop); cable mode must
    always forward the mic, even when the cable or monitor is broken.
    """
    if cable_mode:
        mic_out = resample_to(mic_pcm, 16000, out.sample_rate)
        out.write(mixer.mix(mic_out, voice_chunk))
        if monitor is not None and voice_chunk is not None and not bypass:
            chunk = voice_chunk
            monitor_rate = int(getattr(monitor, "sample_rate", 0) or 0)
            if monitor_rate and monitor_rate != int(out.sample_rate):
                chunk = resample_to(chunk, out.sample_rate, monitor_rate)
            monitor.write(chunk)
        return
    if voice_chunk is not None and not bypass:
        out.write(voice_chunk)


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
        on_recovered: Callable[[], None] | None = None,
    ) -> None:
        self.tts = tts
        self.player = player
        self.on_started = on_started
        self.on_failed = on_failed
        self.on_recovered = on_recovered
        self._pending: list[tuple[int, str]] = []
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._gen = 0
        self._last_error = ""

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
            self._note_ok()
            if self.on_started is not None:
                self.on_started()
            self.player.enqueue_pcm16(audio, src_rate=24000)

    def _next(self):
        with self._lock:
            if self._pending:
                return self._pending.pop(0)
        return None

    def _report(self, exc: Exception) -> None:
        # Deduplicate repeated identical TTS failures (one row per streak, not
        # one per reply) so a missing fallback does not flood the dashboard.
        message = str(exc) or type(exc).__name__
        if message == self._last_error:
            return
        self._last_error = message
        if self.on_failed is not None:
            self.on_failed(message)

    def _note_ok(self) -> None:
        if not self._last_error:
            return
        self._last_error = ""
        if self.on_recovered is not None:
            self.on_recovered()
