"""Cable mode + nghe qua tai nghe (monitor_cable): định tuyến block, không mất mic."""

from __future__ import annotations

import numpy as np
import pytest

from vat.audio.player import resample_to
from vat.audio.runtime import loopback_carries_may, route_audio_block


class FakeMixer:
    def __init__(self) -> None:
        self.calls: list[tuple[np.ndarray, np.ndarray | None]] = []

    def mix(self, mic, tts):
        self.calls.append((mic, tts))
        mic = np.asarray(mic, dtype=np.float32)
        if tts is None:
            return mic + 0.0
        return mic + np.asarray(tts, dtype=np.float32)


class FakeOutput:
    def __init__(self, sample_rate: int = 48000) -> None:
        self.sample_rate = sample_rate
        self.writes: list[np.ndarray] = []

    def write(self, chunk) -> None:
        self.writes.append(np.asarray(chunk, dtype=np.float32))

    def stop(self) -> None:
        pass


def _resample_spy():
    calls = []

    def resample(x, src, dst):
        calls.append((len(x), src, dst))
        return resample_to(x, src, dst)

    return resample, calls


def _mic():
    return np.full(1600, 0.1, dtype=np.float32)  # 0.1s @16k


def _voice(seconds=0.1, rate=48000):
    return np.full(int(seconds * rate), 0.2, dtype=np.float32)


def test_cable_without_monitor_writes_only_mixed_mic_and_voice_to_cable():
    out, mixer, resample, calls = FakeOutput(), FakeMixer(), *_resample_spy()
    voice = _voice()
    route_audio_block(
        cable_mode=True,
        out=out,
        monitor=None,
        mixer=mixer,
        mic_pcm=_mic(),
        voice_chunk=voice,
        bypass=False,
        resample_to=resample,
    )
    assert calls == [(1600, 16000, 48000)]
    assert len(out.writes) == 1
    mixed_mic, mixed_voice = mixer.calls[0]
    assert mixed_voice is voice and mixed_mic.shape == (4800,)
    assert out.writes[0].shape == (4800,)
    assert np.allclose(out.writes[0], 0.1 + 0.2)


def test_cable_with_monitor_writes_voice_to_headset_too():
    out = FakeOutput(48000)
    monitor = FakeOutput(48000)
    mixer = FakeMixer()
    resample, calls = _resample_spy()
    voice = _voice()
    route_audio_block(
        cable_mode=True,
        out=out,
        monitor=monitor,
        mixer=mixer,
        mic_pcm=_mic(),
        voice_chunk=voice,
        bypass=False,
        resample_to=resample,
    )
    assert len(out.writes) == 1 and len(monitor.writes) == 1
    assert np.allclose(monitor.writes[0], voice)
    assert calls == [(1600, 16000, 48000)]  # monitor already at cable rate


def test_cable_monitor_resamples_voice_when_headset_has_other_rate():
    out = FakeOutput(48000)
    monitor = FakeOutput(44100)
    mixer = FakeMixer()
    resample, calls = _resample_spy()
    voice = _voice(0.1, 48000)
    route_audio_block(
        cable_mode=True,
        out=out,
        monitor=monitor,
        mixer=mixer,
        mic_pcm=_mic(),
        voice_chunk=voice,
        bypass=False,
        resample_to=resample,
    )
    assert calls == [(1600, 16000, 48000), (len(voice), 48000, 44100)]
    assert len(monitor.writes) == 1
    assert monitor.writes[0].shape == (len(voice) * 44100 // 48000,)


def test_cable_monitor_silent_when_no_voice_or_bypass():
    out, monitor, mixer = FakeOutput(), FakeOutput(), FakeMixer()
    resample, _ = _resample_spy()
    route_audio_block(
        cable_mode=True,
        out=out,
        monitor=monitor,
        mixer=mixer,
        mic_pcm=_mic(),
        voice_chunk=None,
        bypass=False,
        resample_to=resample,
    )
    assert len(out.writes) == 1 and monitor.writes == []
    route_audio_block(
        cable_mode=True,
        out=out,
        monitor=monitor,
        mixer=mixer,
        mic_pcm=_mic(),
        voice_chunk=_voice(),
        bypass=True,
        resample_to=resample,
    )
    # Bypass: mixer receives voice (the real Mixer ignores it); monitor is muted.
    assert mixer.calls[-1][1] is not None and monitor.writes == []
    assert len(out.writes) == 2


def test_cable_mic_is_always_forwarded_even_if_voice_is_none():
    out, mixer = FakeOutput(44100), FakeMixer()
    resample, calls = _resample_spy()
    route_audio_block(
        cable_mode=True,
        out=out,
        monitor=None,
        mixer=mixer,
        mic_pcm=_mic(),
        voice_chunk=None,
        bypass=False,
        resample_to=resample,
    )
    assert calls == [(1600, 16000, 44100)]
    assert out.writes and out.writes[0].shape == (4410,)
    assert np.allclose(out.writes[0], 0.1)


def test_speaker_mode_writes_only_voice_never_mic():
    out, mixer = FakeOutput(96000), FakeMixer()
    resample, calls = _resample_spy()
    voice = _voice(0.05, 96000)
    route_audio_block(
        cable_mode=False,
        out=out,
        monitor=None,
        mixer=mixer,
        mic_pcm=_mic(),
        voice_chunk=voice,
        bypass=False,
        resample_to=resample,
    )
    assert mixer.calls == [] and calls == []
    assert len(out.writes) == 1 and np.array_equal(out.writes[0], voice)


def test_speaker_mode_skips_voice_on_bypass_or_silence():
    out = FakeOutput()
    resample, _ = _resample_spy()
    for voice, bypass in ((None, False), (_voice(), True), (None, True)):
        route_audio_block(
            cable_mode=False,
            out=out,
            monitor=FakeOutput(),
            mixer=FakeMixer(),
            mic_pcm=_mic(),
            voice_chunk=voice,
            bypass=bypass,
            resample_to=resample,
        )
    assert out.writes == []


def test_speaker_mode_never_touches_monitor():
    monitor = FakeOutput()
    route_audio_block(
        cable_mode=False,
        out=FakeOutput(),
        monitor=monitor,
        mixer=FakeMixer(),
        mic_pcm=_mic(),
        voice_chunk=_voice(0.02, 48000),
        bypass=False,
        resample_to=resample_to,
    )
    assert monitor.writes == []


@pytest.mark.parametrize(
    "cable_mode,monitor_cable,expected",
    [
        (False, False, True),  # speakers: loopback = default output → carries May
        (False, True, True),
        (True, False, False),  # cable only: loopback has game audio, not May
        (True, True, True),  # cable + headphone monitor: loopback records May
    ],
)
def test_loopback_carries_may(cable_mode, monitor_cable, expected):
    assert loopback_carries_may(
        cable_mode=cable_mode, monitor_cable=monitor_cable
    ) is expected
