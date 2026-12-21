import numpy as np
import pytest

from vat.audio.player import VoicePlayer


SR = 48000


def _voice(seconds: float = 0.5, value: float = 0.5) -> np.ndarray:
    return np.full(int(SR * seconds), value, dtype=np.float32)


def test_player_starts_silent():
    p = VoicePlayer(sample_rate=SR)
    assert p.next_chunk(480) is None
    assert not p.active


def test_enqueue_then_drain_in_block_sized_chunks():
    p = VoicePlayer(sample_rate=SR, block=480)
    p.enqueue(_voice(0.1))  # 4800 samples = 10 blocks
    first = p.next_chunk(480)
    assert first is not None and first.shape == (480,)
    assert p.active
    total = first.size
    while (chunk := p.next_chunk(480)) is not None:
        assert chunk.shape == (480,)
        total += chunk.size
    assert total == 4800
    assert not p.active


def test_next_chunk_pads_final_partial_block():
    p = VoicePlayer(sample_rate=SR, block=480)
    p.enqueue(np.ones(500, dtype=np.float32))
    assert p.next_chunk(480).shape == (480,)
    tail = p.next_chunk(480)
    assert tail.shape == (480,)
    assert tail[0] == pytest.approx(1.0) and tail[-1] == 0.0


def test_stop_clears_queue_immediately():
    p = VoicePlayer(sample_rate=SR, block=480)
    p.enqueue(_voice(2.0))
    p.next_chunk(480)
    p.stop()
    assert not p.active
    assert p.next_chunk(480) is None


def test_enqueue_while_speaking_appends():
    p = VoicePlayer(sample_rate=SR, block=480)
    p.enqueue(np.full(480, 0.2, dtype=np.float32))
    p.next_chunk(480)
    p.enqueue(np.full(480, 0.7, dtype=np.float32))
    nxt = p.next_chunk(480)
    assert nxt[0] == pytest.approx(0.7)


def test_remaining_seconds_counts_queued_audio():
    p = VoicePlayer(sample_rate=SR, block=480)
    p.enqueue(_voice(1.0))
    assert p.remaining_s() == pytest.approx(1.0, abs=0.02)
    p.next_chunk(4800)
    assert p.remaining_s() == pytest.approx(0.9, abs=0.02)


def test_resample_24k_voice_to_48k():
    p = VoicePlayer(sample_rate=SR, block=480)
    # 0.5 s of audio sampled at 24 kHz is 12000 samples.
    p.enqueue(np.full(12000, 0.5, dtype=np.float32), src_rate=24000)
    assert p.remaining_s() == pytest.approx(0.5, abs=0.02)


def test_pcm16_bytes_are_converted():
    p = VoicePlayer(sample_rate=SR, block=480)
    p.enqueue_pcm16(b"\x00\x40" * 2400, src_rate=24000)  # 0.1s @ 24k
    assert p.remaining_s() == pytest.approx(0.1, abs=0.01)
    chunk = p.next_chunk(480)
    assert chunk.max() == pytest.approx(0.5, abs=0.01)


def test_empty_enqueue_is_noop():
    p = VoicePlayer(sample_rate=SR, block=480)
    p.enqueue(np.zeros(0, dtype=np.float32))
    assert not p.active
