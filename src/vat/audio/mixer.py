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
    """Writes the mixed stream into the virtual cable.

    Two Windows realities this must survive:
    - CABLE Input can be configured at 44.1 kHz in Sound Control Panel, so a
      hard 48 kHz open fails.
    - The cable can disappear mid-game (driver restart, USB unplug). A write
      error must never propagate: that would kill the audio loop and with it
      the user's own mic.
    """

    def __init__(self, device: str, sample_rate: int = 48000) -> None:
        self.device = device
        self.sample_rate = sample_rate
        self._stream = None
        self.failed = False
        self.error = ""

    def _open(self, sd, rate: int):
        stream = sd.OutputStream(
            samplerate=rate,
            channels=1,
            dtype="float32",
            blocksize=1024,
            device=self.device or None,
        )
        stream.start()
        return stream

    def start(self) -> None:
        from vat.audio.devices import DeviceError
        from vat.deps import describe_import_failure

        try:
            import sounddevice as sd
        except Exception as exc:
            raise DeviceError(
                describe_import_failure(
                    "sounddevice (PortAudio)",
                    exc,
                    purpose="phát âm thanh ra loa/tai nghe",
                    install_hint='pip install -e ".[windows]"',
                    frozen_hint=(
                        "Bản .exe thiếu hoặc không nạp được sounddevice/PortAudio "
                        "để phát âm thanh"
                    ),
                )
            ) from exc

        rate = self.sample_rate
        try:
            self._stream = self._open(sd, rate)
        except Exception as first_exc:
            fallback = 0
            try:
                info = sd.query_devices(self.device or None, "output")
                fallback = int(round(float(info.get("default_samplerate") or 0)))
            except Exception:
                fallback = 0
            if not fallback or fallback == rate:
                raise DeviceError(
                    f"Không mở được '{self.device or 'thiết bị ra mặc định'}' "
                    f"ở {rate} Hz: {first_exc}. Kiểm tra Sound Control Panel → "
                    "CABLE Input → Advanced → Sample rate."
                ) from first_exc
            try:
                self._stream = self._open(sd, fallback)
                rate = fallback
            except Exception as exc:
                raise DeviceError(
                    f"Không mở được '{self.device}' ở {self.sample_rate} Hz "
                    f"lẫn {fallback} Hz: {exc}"
                ) from exc
        self.sample_rate = rate
        self.failed = False

    def write(self, pcm: np.ndarray) -> None:
        if self._stream is None:
            return
        data = np.asarray(pcm, dtype=np.float32).ravel().reshape(-1, 1)
        try:
            self._stream.write(data)
        except Exception as exc:  # noqa: BLE001 - must not break the audio loop
            self.failed = True
            self.error = str(exc)
            return
        if self.failed:
            # The stream is delivering frames again: let the dashboard report
            # recovery and let auto-PTT re-arm for later replies.
            self.failed = False
            self.error = ""

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None


class SpeakerOutput(CableOutput):
    """Phát giọng May ra tai nghe/loa mặc định.

    Dùng ở quán net khi không có quyền cài VB-Cable: mic thật vẫn do Valorant
    dùng trực tiếp, app chỉ chen giọng May vào tai người chơi. Tuyệt đối không
    ghi mic vào thiết bị này — sẽ tạo vòng lặp âm thanh.
    """

