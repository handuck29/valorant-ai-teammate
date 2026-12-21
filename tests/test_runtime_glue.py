import time

import numpy as np

from vat.audio.player import VoicePlayer
from vat.audio.runtime import BargeIn, TTSWorker, to_pcm16


SR = 16000


def test_to_pcm16_scales_to_int16():
    pcm = to_pcm16(np.array([0.0, 0.5, -0.5, 1.5, -1.5], dtype=np.float32))
    vals = np.frombuffer(pcm, dtype=np.int16)
    assert vals.tolist() == [0, 16383, -16383, 32767, -32768]


def test_barge_in_triggers_after_sustained_voice():
    b = BargeIn(threshold_s=0.3)
    assert not b.push(speaking=True, voice=True, dt=0.1)
    assert not b.push(speaking=True, voice=True, dt=0.1)
    assert b.push(speaking=True, voice=True, dt=0.1)


def test_barge_in_ignores_short_blips():
    b = BargeIn(threshold_s=0.3)
    assert not b.push(speaking=True, voice=True, dt=0.1)
    assert not b.push(speaking=True, voice=False, dt=0.1)
    assert not b.push(speaking=True, voice=True, dt=0.1)
    assert not b.push(speaking=True, voice=True, dt=0.1)


def test_barge_in_requires_ai_speaking():
    b = BargeIn(threshold_s=0.3)
    for _ in range(5):
        assert not b.push(speaking=False, voice=True, dt=0.1)


def test_to_pcm16_empty():
    assert to_pcm16(np.zeros(0, dtype=np.float32)) == b""


class StubTTS:
    def __init__(self, pcm24: bytes) -> None:
        self.pcm24 = pcm24
        self.spoken: list[str] = []
        self.done = __import__("threading").Event()

    def speak(self, text: str):
        self.spoken.append(text)
        yield self.pcm24
        self.done.set()


def _pcm24(seconds: float) -> bytes:
    n = int(24000 * seconds)
    return np.full(n, 8000, dtype=np.int16).tobytes()


def test_worker_plays_submitted_text():
    tts = StubTTS(_pcm24(0.2))
    player = VoicePlayer(sample_rate=48000, block=480)
    echo_calls: list[float] = []
    w = TTSWorker(tts, player, on_started=lambda: echo_calls.append(time.monotonic()))
    w.start()
    try:
        w.submit("chào đội")
        assert tts.done.wait(2.0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and player.remaining_s() == 0:
            time.sleep(0.01)
        assert player.remaining_s() > 0.05
        assert echo_calls and len(echo_calls) == 1
        assert tts.spoken == ["chào đội"]
    finally:
        w.stop()


def test_worker_cancel_drops_queued_audio():
    tts = StubTTS(_pcm24(1.0))
    player = VoicePlayer(sample_rate=48000, block=480)
    w = TTSWorker(tts, player)
    w.start()
    try:
        w.submit("một câu dài")
        assert tts.done.wait(2.0)
        w.cancel()
        assert player.remaining_s() == 0
    finally:
        w.stop()


def test_worker_cancel_skips_text_not_yet_spoken():
    class SlowTTS(StubTTS):
        def speak(self, text: str):
            if text == "một":
                self.spoken.append(text)
                yield _pcm24(0.05)
                self.done.set()
                return
            self.spoken.append(text)
            yield _pcm24(0.05)

    tts = SlowTTS(_pcm24(0.05))
    player = VoicePlayer(sample_rate=48000, block=480)
    w = TTSWorker(tts, player)
    w.start()
    try:
        w.submit("một")
        w.submit("hai")
        assert tts.done.wait(2.0)
        w.cancel()
        time.sleep(0.2)
        assert "hai" not in tts.spoken
    finally:
        w.stop()


def test_worker_survives_tts_error():
    class BoomTTS:
        def speak(self, text: str):
            raise RuntimeError("api down")
            yield b""

    player = VoicePlayer(sample_rate=48000, block=480)
    w = TTSWorker(BoomTTS(), player)
    w.start()
    try:
        w.submit("chào")
        time.sleep(0.1)
        # Worker thread is still alive and accepts a new job.
        assert w.alive
    finally:
        w.stop()
