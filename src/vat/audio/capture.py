"""Ghi âm hai nguồn: loopback (đồng đội) và mic thật (chính bạn)."""

from __future__ import annotations

from typing import Protocol

import numpy as np

from vat.audio.devices import DeviceError, describe_missing
from vat.audio.ring import RingBuffer
from vat.config import AudioConfig

TARGET_SR = 16000


def to_mono16k(chunk: np.ndarray, src_rate: int) -> np.ndarray:
    """Downmix to mono and resample to 16 kHz."""
    data = np.asarray(chunk, dtype=np.float32)
    if data.ndim == 2:
        data = data.mean(axis=1)
    data = data.ravel()
    if src_rate == TARGET_SR or data.size == 0:
        return data.astype(np.float32)

    target_len = int(round(data.size * TARGET_SR / src_rate))
    if target_len <= 0:
        return np.zeros(0, dtype=np.float32)
    try:
        import soxr

        return np.asarray(soxr.resample(data, src_rate, TARGET_SR), dtype=np.float32)
    except Exception:
        idx = np.linspace(0, data.size - 1, target_len)
        return np.interp(idx, np.arange(data.size), data).astype(np.float32)


class CaptureSource(Protocol):
    name: str

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def read(self, n: int) -> np.ndarray: ...


class FakeCapture:
    """Feeds pre-recorded chunks; returns silence once exhausted."""

    def __init__(self, name: str, chunks: list[np.ndarray]) -> None:
        self.name = name
        self._chunks = [np.asarray(c, dtype=np.float32).ravel() for c in chunks]
        self._i = 0
        self.stopped = False

    def start(self) -> None:
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True

    def read(self, n: int) -> np.ndarray:
        if self._i >= len(self._chunks):
            return np.zeros(n, dtype=np.float32)
        chunk = self._chunks[self._i]
        self._i += 1
        if chunk.size >= n:
            return chunk[:n]
        return np.pad(chunk, (0, n - chunk.size))


class _BufferCapture:
    """Shared buffering for the two real capture backends."""

    def __init__(self, cfg: AudioConfig, name: str) -> None:
        self.cfg = cfg
        self.name = name
        self._ring = RingBuffer(capacity=int(TARGET_SR * 30))
        self._stream = None

    def read(self, n: int) -> np.ndarray:
        return self._ring.read_last(n)

    def _push(self, indata) -> None:
        self._ring.push(to_mono16k(indata, self.cfg.sample_rate))

    def start(self) -> None:  # pragma: no cover - needs Windows audio
        raise NotImplementedError

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None


class LoopbackCapture(_BufferCapture):
    """Records everything the game plays out of the speakers."""

    def __init__(self, cfg: AudioConfig) -> None:
        super().__init__(cfg, "loopback")

    def start(self) -> None:  # pragma: no cover - needs Windows audio
        try:
            import pyaudiowpatch as pyaudio
        except Exception as exc:
            raise DeviceError(describe_missing("PyAudioWPatch (chỉ có trên Windows)")) from exc

        self._pa = pyaudio.PyAudio()
        try:
            device = self._pa.get_default_wasapi_loopback()
            if self.cfg.loopback_device:
                for info in self._pa.get_loopback_device_info_generator():
                    if self.cfg.loopback_device.lower() in info["name"].lower():
                        device = info
                        break
            rate = int(device["defaultSampleRate"])
            channels = int(device["maxInputChannels"])
            self._stream = self._pa.open(
                format=pyaudio.paFloat32,
                channels=channels,
                rate=rate,
                frames_per_buffer=1024,
                input=True,
                input_device_index=device["index"],
                stream_callback=self._callback,
            )
            self._stream.start_stream()
        except Exception:
            self._pa.terminate()
            raise

    def _callback(self, in_data, frame_count, time_info, status):  # pragma: no cover
        import pyaudiowpatch as pyaudio

        frames = np.frombuffer(in_data, dtype=np.float32)
        if frames.size:
            self._ring.push(to_mono16k(frames.reshape(-1, 2) if frames.size % 2 == 0 else frames,
                                       self.cfg.sample_rate))
        return (None, pyaudio.paContinue)


class MicCapture(_BufferCapture):
    """Records the player's own microphone."""

    def __init__(self, cfg: AudioConfig) -> None:
        super().__init__(cfg, "mic")

    def start(self) -> None:  # pragma: no cover - needs audio hardware
        try:
            import sounddevice as sd
        except Exception as exc:
            raise DeviceError(describe_missing("sounddevice")) from exc

        device = self.cfg.mic_device or None
        try:
            self._stream = sd.InputStream(
                samplerate=self.cfg.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=1024,
                device=device,
                callback=self._sd_callback,
            )
            self._stream.start()
        except Exception as exc:
            raise DeviceError(
                f"Không mở được mic '{self.cfg.mic_device or 'mặc định'}': {exc}"
            ) from exc

    def _sd_callback(self, indata, frames, time_info, status):  # pragma: no cover
        self._push(indata)
