"""Cắt lời nói thành từng câu (utterance) bằng năng lượng + VAD."""

from __future__ import annotations

from typing import Callable

import numpy as np

from vat.config import GateConfig

FRAME_MS = 20


def frame_energy(frame: np.ndarray) -> float:
    """RMS of a frame."""
    if frame.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(frame, dtype=np.float64))))


def bandpass(pcm: np.ndarray, sr: int, low: float = 250.0, high: float = 4000.0) -> np.ndarray:
    """Zero out everything outside the voice band, via FFT."""
    data = np.asarray(pcm, dtype=np.float32).ravel()
    if data.size == 0:
        return data
    spectrum = np.fft.rfft(data)
    freqs = np.fft.rfftfreq(data.size, d=1.0 / sr)
    spectrum[(freqs < low) | (freqs > high)] = 0.0
    return np.fft.irfft(spectrum, n=data.size).astype(np.float32)


class Segmenter:
    """Accumulate frames into utterances separated by silence."""

    def __init__(
        self, cfg: GateConfig, is_speech: Callable[[np.ndarray], bool] | None = None
    ) -> None:
        self.cfg = cfg
        self._is_speech = is_speech or self._default_detector()
        self._pending = np.zeros(0, dtype=np.float32)
        self._active = False
        self._voiced = np.zeros(0, dtype=np.float32)
        self._voiced_s = 0.0
        self._tail: list[np.ndarray] = []
        self._silence = 0.0

    def _default_detector(self) -> Callable[[np.ndarray], bool]:
        vad = _try_webrtcvad(self.cfg.vad_aggressiveness)

        def detect(frame: np.ndarray) -> bool:
            if vad is not None:
                try:
                    pcm16 = np.clip(frame * 32767.0, -32768, 32767).astype(np.int16)
                    return vad.is_speech(pcm16.tobytes(), 16000)
                except Exception:
                    pass
            return frame_energy(frame) > self.cfg.energy_floor

        return detect

    def push(self, pcm: np.ndarray) -> list[np.ndarray]:
        self._pending = np.concatenate(
            [self._pending, np.asarray(pcm, dtype=np.float32).ravel()]
        )
        frame_len = int(16000 * FRAME_MS / 1000)
        out: list[np.ndarray] = []

        while self._pending.size >= frame_len:
            frame = self._pending[:frame_len]
            self._pending = self._pending[frame_len:]
            done = self._consume(frame)
            if done is not None:
                out.append(done)
        return out

    def _consume(self, frame: np.ndarray) -> np.ndarray | None:
        speech = self._is_speech(frame)
        frame_s = frame.size / 16000.0

        if not self._active:
            if speech:
                self._active = True
                self._voiced = frame.copy()
                self._voiced_s = frame_s
                self._tail = []
                self._silence = 0.0
            return None

        if speech:
            # Flush any buffered quiet frames: they sit inside the sentence.
            if self._tail:
                self._voiced = np.concatenate([self._voiced, *self._tail])
                self._tail = []
            self._voiced = np.concatenate([self._voiced, frame])
            self._voiced_s += frame_s
            self._silence = 0.0
        else:
            self._tail.append(frame)
            self._silence += frame_s

        too_long = self._voiced_s >= self.cfg.max_utterance_s
        quiet_enough = self._silence >= self.cfg.end_silence_s
        if not (too_long or quiet_enough):
            return None

        # Keep one trailing frame so the last syllable is not clipped, but
        # never count the silence towards length or the minimum-duration check.
        keep_tail = self._tail[:1]
        utterance = (
            np.concatenate([self._voiced, *keep_tail]) if keep_tail else self._voiced
        )
        voiced_s = self._voiced_s
        self._reset()
        if voiced_s < self.cfg.min_speech_s:
            return None
        return utterance

    def _reset(self) -> None:
        self._active = False
        self._voiced = np.zeros(0, dtype=np.float32)
        self._voiced_s = 0.0
        self._tail = []
        self._silence = 0.0


def _try_webrtcvad(aggressiveness: int):
    try:
        import webrtcvad
    except Exception:
        return None
    try:
        return webrtcvad.Vad(int(aggressiveness))
    except Exception:
        return None
