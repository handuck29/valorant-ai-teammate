"""Ghi âm hai nguồn: loopback (đồng đội) và mic thật (chính bạn)."""

from __future__ import annotations

from typing import Protocol

import numpy as np

from vat.audio.devices import DeviceError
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
        self._pa = None
        self.channels = 1
        # Rate the device actually opened at; may differ from cfg.sample_rate.
        self.capture_rate = cfg.sample_rate

    def read(self, n: int) -> np.ndarray:
        return self._ring.read_last(n)

    def _on_frames(self, frames: np.ndarray) -> None:
        """Frames already shaped as (samples, channels) or (samples,) in float32."""
        data = np.asarray(frames, dtype=np.float32)
        if data.ndim == 2 and self.channels > 1:
            data = data.reshape(-1, self.channels).mean(axis=1)
        self._ring.push(to_mono16k(data, self.capture_rate))

    def _push(self, indata) -> None:
        self._on_frames(indata)

    def start(self) -> None:  # pragma: no cover - needs Windows audio
        raise NotImplementedError

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None
        if self._pa is not None:
            try:
                self._pa.terminate()
            finally:
                self._pa = None


class LoopbackCapture(_BufferCapture):
    """Records everything the game plays out of the speakers."""

    def __init__(self, cfg: AudioConfig) -> None:
        super().__init__(cfg, "loopback")

    def start(self) -> None:  # pragma: no cover - needs Windows audio
        from vat.deps import describe_import_failure

        try:
            import pyaudiowpatch as pyaudio
        except Exception as exc:
            raise DeviceError(
                describe_import_failure(
                    "PyAudioWPatch (WASAPI loopback)",
                    exc,
                    purpose="thu âm thanh đồng đội trong game",
                    install_hint="pip install PyAudioWPatch (chỉ có trên Windows)",
                    frozen_hint=(
                        "Bản .exe thiếu hoặc không nạp được PyAudioWPatch "
                        "để thu âm thanh game"
                    ),
                )
            ) from exc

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
            self.channels = max(1, channels)
            self.capture_rate = rate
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

        try:
            frames = np.frombuffer(in_data, dtype=np.float32)
            if frames.size:
                channels = max(1, int(self.channels))
                usable = (frames.size // channels) * channels
                if usable:
                    # Interleaved bytes -> (frames, channels) so _on_frames can downmix.
                    self._on_frames(frames[:usable].reshape(-1, channels))
        except Exception:  # noqa: BLE001 - a bad buffer must not kill capture
            pass
        return (None, pyaudio.paContinue)


class MicCapture(_BufferCapture):
    """Records the player's own microphone."""

    def __init__(self, cfg: AudioConfig) -> None:
        super().__init__(cfg, "mic")

    def start(self) -> None:  # pragma: no cover - needs audio hardware
        from vat.deps import describe_import_failure

        try:
            import sounddevice as sd
        except Exception as exc:
            raise DeviceError(
                describe_import_failure(
                    "sounddevice (PortAudio)",
                    exc,
                    purpose="thu giọng nói từ micro",
                    install_hint='pip install -e ".[windows]"',
                    frozen_hint=(
                        "Bản .exe thiếu hoặc không nạp được sounddevice/PortAudio "
                        "để thu micro"
                    ),
                )
            ) from exc

        device = self.cfg.mic_device or None
        rate = self.cfg.sample_rate
        try:
            self._stream = sd.InputStream(
                samplerate=rate,
                channels=1,
                dtype="float32",
                blocksize=1024,
                device=device,
                callback=self._sd_callback,
            )
            self._stream.start()
        except Exception as first_exc:
            # Bluetooth headsets and some USB mics refuse 48 kHz. Fall back to
            # the device's own default rate instead of failing to start.
            try:
                info = sd.query_devices(device, "input")
                fallback = int(round(float(info.get("default_samplerate") or 0)))
            except Exception:
                fallback = 0
            if not fallback or fallback == rate:
                raise DeviceError(
                    f"Không mở được mic '{self.cfg.mic_device or 'mặc định'}': {first_exc}"
                ) from first_exc
            try:
                self._stream = sd.InputStream(
                    samplerate=fallback,
                    channels=1,
                    dtype="float32",
                    blocksize=1024,
                    device=device,
                    callback=self._sd_callback,
                )
                self._stream.start()
                rate = fallback
            except Exception as exc:
                raise DeviceError(
                    f"Không mở được mic '{self.cfg.mic_device or 'mặc định'}' "
                    f"ở {self.cfg.sample_rate} Hz lẫn {fallback} Hz: {exc}"
                ) from exc
        self.capture_rate = rate

    def _sd_callback(self, indata, frames, time_info, status):  # pragma: no cover
        self._push(indata)
