import numpy as np
from vat.audio.mixer import Mixer, soft_clip


def test_soft_clip_bounds():
    x = np.array([-3.0, -0.5, 0.0, 0.5, 3.0], dtype=np.float32)
    y = soft_clip(x)
    assert y.min() >= -1.0 and y.max() <= 1.0
    assert abs(float(y[2])) < 1e-6


def test_soft_clip_monotonic():
    x = np.linspace(-2, 2, 20, dtype=np.float32)
    y = soft_clip(x)
    assert np.all(np.diff(y) > 0)


def test_mix_sums():
    m = Mixer()
    out = m.mix(np.full(10, 0.2, dtype=np.float32), np.full(10, 0.3, dtype=np.float32))
    assert abs(float(out[0]) - 0.5) < 1e-5


def test_mix_does_not_exceed_unity():
    m = Mixer()
    out = m.mix(np.full(10, 0.9, dtype=np.float32), np.full(10, 0.9, dtype=np.float32))
    assert out.max() <= 1.0


def test_bypass_passes_mic_only():
    m = Mixer(bypass=True)
    mic = np.full(10, 0.2, dtype=np.float32)
    out = m.mix(mic, np.full(10, 0.9, dtype=np.float32))
    np.testing.assert_allclose(out, mic)


def test_bypass_toggle():
    m = Mixer()
    assert not m.bypass
    m.set_bypass(True)
    assert m.bypass


def test_mix_pads_shorter_tts():
    m = Mixer()
    out = m.mix(np.zeros(10, dtype=np.float32), np.ones(4, dtype=np.float32))
    assert out.shape == (10,)


def test_mix_pads_shorter_mic():
    m = Mixer()
    out = m.mix(np.zeros(4, dtype=np.float32), np.ones(10, dtype=np.float32))
    assert out.shape == (10,)


def test_mix_no_tts_returns_mic():
    m = Mixer()
    mic = np.full(5, 0.3, dtype=np.float32)
    np.testing.assert_allclose(m.mix(mic, None), mic)
