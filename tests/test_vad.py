import numpy as np
from vat.audio.ring import RingBuffer
from vat.audio.vad import Segmenter, bandpass, frame_energy
from vat.config import GateConfig

SR = 16000


def _tone(sec, amp=0.3):
    t = np.arange(int(SR * sec)) / SR
    return (amp * np.sin(2 * np.pi * 440 * t)).astype(np.float32)


def _silence(sec):
    return np.zeros(int(SR * sec), dtype=np.float32)


def test_ring_read_last():
    rb = RingBuffer(capacity=100)
    rb.push(np.arange(60, dtype=np.float32))
    rb.push(np.arange(60, dtype=np.float32))
    out = rb.read_last(50)
    assert out.shape == (50,)


def test_ring_wraps_and_keeps_order():
    rb = RingBuffer(capacity=10)
    rb.push(np.arange(8, dtype=np.float32))
    rb.push(np.arange(8, 14, dtype=np.float32))
    assert list(rb.read_last(10)) == [4, 5, 6, 7, 8, 9, 10, 11, 12, 13]


def test_ring_oversized_push_keeps_tail():
    rb = RingBuffer(capacity=5)
    rb.push(np.arange(20, dtype=np.float32))
    assert list(rb.read_last(5)) == [15, 16, 17, 18, 19]


def test_energy_orders_signals():
    assert frame_energy(_tone(0.02)) > frame_energy(_silence(0.02))


def test_bandpass_attenuates_low():
    low = np.sin(2 * np.pi * 80 * np.arange(SR) / SR).astype(np.float32)
    assert np.abs(bandpass(low, SR)).mean() < np.abs(low).mean() * 0.3


def test_bandpass_keeps_voice_band():
    voice = np.sin(2 * np.pi * 800 * np.arange(SR) / SR).astype(np.float32)
    assert np.abs(bandpass(voice, SR)).mean() > np.abs(voice).mean() * 0.7


def test_segmenter_emits_one_utterance():
    seg = Segmenter(GateConfig(), is_speech=lambda f: frame_energy(f) > 0.01)
    out = seg.push(_silence(1.0))
    out += seg.push(_tone(1.0))
    out += seg.push(_silence(1.0))
    assert len(out) == 1
    assert 0.8 < len(out[0]) / SR < 1.4


def test_segmenter_skips_short_blips():
    seg = Segmenter(GateConfig(min_speech_s=0.4), is_speech=lambda f: frame_energy(f) > 0.01)
    seg.push(_silence(0.5))
    seg.push(_tone(0.1))
    out = seg.push(_silence(0.5))
    assert out == []


def test_segmenter_truncates_long():
    seg = Segmenter(GateConfig(max_utterance_s=1.0), is_speech=lambda f: frame_energy(f) > 0.01)
    seg.push(_silence(0.2))
    out = []
    for _ in range(40):
        out += seg.push(_tone(0.1))
    assert out and len(out[0]) <= int(SR * 1.0) + int(SR * 0.05)


def test_segmenter_two_utterances():
    seg = Segmenter(GateConfig(), is_speech=lambda f: frame_energy(f) > 0.01)
    out = seg.push(_silence(0.5))
    out += seg.push(_tone(0.8))
    out += seg.push(_silence(0.8))
    out += seg.push(_tone(0.8))
    out += seg.push(_silence(0.8))
    assert len(out) == 2
