import numpy as np
from vat.audio.capture import FakeCapture, to_mono16k


def test_to_mono_averages_channels():
    stereo = np.array([[0.2, 0.4], [0.2, 0.4]], dtype=np.float32)
    out = to_mono16k(stereo, 16000)
    assert out.ndim == 1
    assert abs(float(out[0]) - 0.3) < 1e-5


def test_to_mono_resamples_length():
    pcm = np.zeros(48000, dtype=np.float32)
    assert len(to_mono16k(pcm, 48000)) == 16000


def test_to_mono_resample_preserves_shape_of_signal():
    t = np.arange(48000) / 48000
    pcm = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    out = to_mono16k(pcm, 48000)
    assert len(out) == 16000
    assert np.abs(out).max() > 0.9


def test_to_mono_passthrough_at_16k():
    pcm = np.ones(100, dtype=np.float32)
    assert len(to_mono16k(pcm, 16000)) == 100


def test_to_mono_empty():
    assert to_mono16k(np.zeros(0, dtype=np.float32), 48000).size == 0


def test_fake_capture_yields_chunks():
    c = FakeCapture("mic", [np.ones(10, dtype=np.float32)])
    c.start()
    assert c.read(10).shape == (10,)
    c.stop()
    assert c.stopped


def test_fake_capture_pads_and_then_silence():
    c = FakeCapture("mic", [np.ones(4, dtype=np.float32)])
    c.start()
    first = c.read(10)
    assert first.shape == (10,) and first[4] == 0.0
    second = c.read(10)
    assert np.all(second == 0.0)
