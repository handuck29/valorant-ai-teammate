"""Phát giọng May theo từng khối nhỏ để cắt lời (barge-in) được ngay lập tức."""

from __future__ import annotations

import numpy as np


def resample_to(x: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample mono float32 audio; falls back to linear interpolation."""
    data = np.asarray(x, dtype=np.float32).ravel()
    if data.size == 0 or src_rate == dst_rate:
        return data
    target_len = int(round(data.size * dst_rate / src_rate))
    if target_len <= 0:
        return np.zeros(0, dtype=np.float32)
    try:
        import soxr

        return np.asarray(soxr.resample(data, src_rate, dst_rate), dtype=np.float32)
    except Exception:
        idx = np.linspace(0, data.size - 1, target_len)
        return np.interp(idx, np.arange(data.size), data).astype(np.float32)


class VoicePlayer:
    """Holds the voice May is currently speaking and hands out block-sized pieces."""

    def __init__(self, sample_rate: int = 48000, block: int = 480) -> None:
        self.sample_rate = sample_rate
        self.block = block
        self._buf = np.zeros(0, dtype=np.float32)
        self._pos = 0

    @property
    def active(self) -> bool:
        return self._pos < self._buf.size

    def enqueue(self, audio: np.ndarray, *, src_rate: int | None = None) -> None:
        data = resample_to(audio, src_rate or self.sample_rate, self.sample_rate)
        if data.size == 0:
            return
        if self.active:
            self._buf = np.concatenate([self._buf[self._pos :], data])
        else:
            self._buf = data
        self._pos = 0

    def enqueue_pcm16(self, pcm: bytes, *, src_rate: int = 24000) -> None:
        """TTS APIs return signed 16-bit little-endian mono PCM."""
        if not pcm:
            return
        usable = (len(pcm) // 2) * 2
        samples = np.frombuffer(pcm[:usable], dtype=np.int16).astype(np.float32) / 32768.0
        self.enqueue(samples, src_rate=src_rate)

    def remaining_s(self) -> float:
        return max(0, self._buf.size - self._pos) / float(self.sample_rate)

    def next_chunk(self, n: int | None = None) -> np.ndarray | None:
        """Return exactly `n` samples (zero-padded), or None when nothing is left."""
        if not self.active:
            return None
        n = int(n or self.block)
        piece = self._buf[self._pos : self._pos + n]
        self._pos += piece.size
        if piece.size < n:
            piece = np.pad(piece, (0, n - piece.size))
        if not self.active:
            self._buf = np.zeros(0, dtype=np.float32)
            self._pos = 0
        return piece.astype(np.float32)

    def stop(self) -> None:
        """Barge-in: drop whatever is left to say, right now."""
        self._buf = np.zeros(0, dtype=np.float32)
        self._pos = 0
