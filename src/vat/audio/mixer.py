"""Trộn mic thật với giọng May và đẩy vào CABLE Input."""

from __future__ import annotations

import numpy as np


SOFT_CLIP_KNEE = 0.7


def soft_clip(x: np.ndarray) -> np.ndarray:
    """Limit to [-1, 1]. Quiet speech passes untouched; loud peaks are compressed."""
    data = np.asarray(x, dtype=np.float32)
    mag = np.abs(data)
    over = mag > SOFT_CLIP_KNEE
    if not np.any(over):
        return data.astype(np.float32)
    headroom = 1.0 - SOFT_CLIP_KNEE
    compressed = SOFT_CLIP_KNEE + headroom * np.tanh((mag[over] - SOFT_CLIP_KNEE) / headroom)
    out = data.copy()
    out[over] = np.sign(data[over]) * compressed
    return out.astype(np.float32)


class Mixer:
    def __init__(self, sample_rate: int = 48000, *, bypass: bool = False) -> None:
        self.sample_rate = sample_rate
        self.bypass = bypass

    def set_bypass(self, value: bool) -> None:
        self.bypass = value

    def mix(self, mic: np.ndarray, tts: np.ndarray | None) -> np.ndarray:
        mic = np.asarray(mic, dtype=np.float32).ravel()
        if self.bypass or tts is None:
            return mic.copy()

        voice = np.asarray(tts, dtype=np.float32).ravel()
        if voice.size == 0:
            return mic.copy()
        if voice.size < mic.size:
            voice = np.pad(voice, (0, mic.size - voice.size))
        elif voice.size > mic.size:
            mic = np.pad(mic, (0, voice.size - mic.size))
        return soft_clip(mic + voice)


class CableOutput:
    """Writes the mixed stream into the virtual cable."""

    def __init__(self, device: str, sample_rate: int = 48000) -> None:
        self.device = device
        self.sample_rate = sample_rate
        self._stream = None

    def start(self) -> None:  # pragma: no cover - needs audio hardware
        import sounddevice as sd

        self._stream = sd.OutputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=1024,
            device=self.device or None,
        )
        self._stream.start()

    def write(self, pcm: np.ndarray) -> None:  # pragma: no cover
        if self._stream is None:
            return
        data = np.asarray(pcm, dtype=np.float32).ravel().reshape(-1, 1)
        self._stream.write(data)

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None
