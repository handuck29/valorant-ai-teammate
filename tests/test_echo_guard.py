import os

from vat.audio.echo_guard import EchoGuard
from vat.audio.helper import parent_alive


def test_echo_window_active():
    g = EchoGuard(tail_ms=300)
    g.note_tts(duration_s=1.0, now=10.0)
    assert g.is_echo(10.5)
    assert g.is_echo(11.2)
    assert not g.is_echo(11.5)


def test_echo_reset():
    g = EchoGuard()
    g.note_tts(1.0, 10.0)
    g.reset()
    assert not g.is_echo(10.1)


def test_echo_never_shortens():
    g = EchoGuard(tail_ms=300)
    g.note_tts(2.0, 10.0)
    g.note_tts(0.1, 10.5)
    assert g.is_echo(12.2)


def test_echo_remaining():
    g = EchoGuard(tail_ms=300)
    g.note_tts(1.0, 0.0)
    assert abs(g.remaining(0.5) - 0.8) < 1e-6
    assert g.remaining(5.0) == 0.0


def test_parent_alive_self():
    assert parent_alive(os.getpid())
    assert not parent_alive(999999)


def test_parent_alive_invalid():
    assert not parent_alive(0)
    assert not parent_alive(-5)
