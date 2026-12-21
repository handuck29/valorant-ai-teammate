import numpy as np

from vat.audio.capture import LoopbackCapture, MicCapture, to_mono16k
from vat.audio.ring import RingBuffer
from vat.config import AudioConfig


def test_ring_read_last_pads_when_not_enough_data():
    rb = RingBuffer(capacity=100)
    rb.push(np.ones(10, dtype=np.float32))
    out = rb.read_last(50)
    assert out.shape == (50,)
    assert out[-10:].tolist() == [1.0] * 10
    assert out[0] == 0.0


def test_ring_read_last_zero_before_any_data():
    rb = RingBuffer(capacity=10)
    assert rb.read_last(8).shape == (8,)


def test_loopback_callback_uses_real_channel_count():
    cap = LoopbackCapture(AudioConfig(sample_rate=48000))
    stereo = np.array([[0.2, 0.4], [0.2, 0.4]], dtype=np.float32)
    cap._channels = 2
    cap._on_frames(stereo)
    mono = cap.read(2)
    assert abs(float(mono[-1]) - 0.3) < 1e-5


def test_loopback_callback_handles_mono_stream():
    cap = LoopbackCapture(AudioConfig(sample_rate=16000))
    cap._channels = 1
    cap._on_frames(np.array([0.5, -0.5], dtype=np.float32))
    mono = cap.read(2)
    assert mono[-2:].tolist() == [0.5, -0.5]


def test_loopback_callback_odd_buffer_does_not_crash():
    cap = LoopbackCapture(AudioConfig(sample_rate=48000))
    cap._channels = 2
    # A truncated buffer (odd number of floats) must not raise.
    cap._on_frames(np.arange(5, dtype=np.float32))
    assert cap.read(4).shape == (4,)


def test_loopback_callback_downmixes_interleaved_stereo(monkeypatch):
    """PyAudioWPatch hands the callback interleaved bytes, not a 2-D array.

    Without reshaping, the L/R samples are treated as mono: half the length,
    double-speed, and the two channels leak into each other.
    """
    import sys
    import types

    fake = types.ModuleType("pyaudiowpatch")
    fake.paContinue = 0
    monkeypatch.setitem(sys.modules, "pyaudiowpatch", fake)

    cap = LoopbackCapture(AudioConfig(sample_rate=48000))
    cap.channels = 2
    frames = np.tile(np.array([0.2, -0.4], dtype=np.float32), 480)  # 480 stereo frames
    in_data = frames.tobytes()
    ret = cap._callback(in_data, 480, None, 0)
    assert ret[1] == fake.paContinue

    out = cap.read(320)  # 480 frames @48k -> 160 samples? No: 480 stereo frames = 960 floats; 480 frames = 10ms -> 160 @16k
    assert out.shape == (320,)
    tail = out[-160:]
    assert np.all(np.abs(tail - (-0.1)) < 0.05), f"got {tail[:8]}"


def test_loopback_callback_handles_odd_buffer():
    import sys
    import types

    fake = types.ModuleType("pyaudiowpatch")
    fake.paContinue = 0
    sys.modules["pyaudiowpatch"] = fake
    try:
        cap = LoopbackCapture(AudioConfig(sample_rate=48000))
        cap.channels = 2
        in_data = np.arange(9, dtype=np.float32).tobytes()  # truncated: odd count
        ret = cap._callback(in_data, 4, None, 0)
        assert ret[1] == fake.paContinue
        assert cap.read(4).shape == (4,)
    finally:
        sys.modules.pop("pyaudiowpatch", None)


def test_mic_capture_defaults_to_one_channel():
    assert MicCapture(AudioConfig()).channels == 1


def test_to_mono16k_keeps_loud_signal_loud():
    t = np.arange(4800) / 48000
    pcm = (0.8 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
    out = to_mono16k(pcm, 48000)
    assert np.abs(out).max() > 0.6
