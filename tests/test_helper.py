import pytest

from vat.audio.helper import forward_mic_to_cable


class FakeStream:
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = list(chunks)
        self.written: list[bytes] = []
        self.closed = False

    def read(self, n: int) -> tuple[bytes, bool]:
        if self.chunks:
            return self.chunks.pop(0), False
        return b"", False

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def stop(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


def _opener(chunks: list[bytes]):
    made: dict[str, FakeStream] = {}

    def open_streams(mic: str, cable: str):
        src = FakeStream(chunks)
        dst = FakeStream([])
        made["src"] = src
        made["dst"] = dst
        return src, dst

    return open_streams, made


def test_does_not_write_while_parent_alive():
    opener, made = _opener([b"\x01" * 4] * 5)
    forward_mic_to_cable(
        "mic", "cable", 1234,
        alive=lambda pid: True,
        open_streams=opener,
        clock=lambda: 0.0,
    )
    assert made["dst"].written == []
    assert made["src"].closed and made["dst"].closed


def test_starts_writing_after_parent_dies():
    opener, made = _opener([b"\x02" * 4] * 5)
    calls = {"n": 0}

    def alive(pid: int) -> bool:
        calls["n"] += 1
        return calls["n"] <= 2

    forward_mic_to_cable(
        "mic", "cable", 1234,
        alive=alive,
        open_streams=opener,
        clock=lambda: 0.0,
        grace_s=10.0,
    )
    assert made["dst"].written == [b"\x02" * 4] * 3


def test_exits_after_grace_and_closes_streams():
    opener, made = _opener([b"\x03" * 4] * 50)
    now = {"t": 0.0}

    def clock() -> float:
        now["t"] += 5.0
        return now["t"]

    forward_mic_to_cable(
        "mic", "cable", 1,
        alive=lambda pid: False,
        open_streams=opener,
        clock=clock,
        grace_s=10.0,
    )
    assert made["src"].closed and made["dst"].closed
    assert len(made["dst"].written) < 50


def test_grace_zero_keeps_forwarding_forever():
    opener, made = _opener([b"\x04" * 4] * 200)
    forward_mic_to_cable(
        "mic", "cable", 1,
        alive=lambda pid: False,
        open_streams=opener,
        clock=lambda: 1e9,
        grace_s=0.0,
    )
    assert len(made["dst"].written) == 200
    assert made["src"].closed


def test_negative_grace_means_never_give_up():
    opener, made = _opener([b"\x05" * 4] * 10)
    forward_mic_to_cable(
        "mic", "cable", 1,
        alive=lambda pid: False,
        open_streams=opener,
        clock=lambda: 1e9,
        grace_s=-1.0,
    )
    assert len(made["dst"].written) == 10
