"""Overlay model: hết giờ thì biến mất, không chồng chất, đếm ngược đúng."""

from vat.draw.commands import DrawAction
from vat.draw.model import MAX_LINES, OverlayModel, format_remaining


def _timer(seconds, label="Bom"):
    return DrawAction("timer", seconds=seconds, label=label)


def _text(text, ttl=0.0):
    return DrawAction("text", text=text, ttl_s=ttl)


def test_format_remaining():
    assert format_remaining(40) == "0:40"
    assert format_remaining(65) == "1:05"
    assert format_remaining(0.2) == "0:01"
    assert format_remaining(-3) == "0:00"


def test_timer_counts_down():
    m = OverlayModel()
    m.apply([_timer(40)], now=100.0)
    assert m.lines(100.0)[0].text == "Bom 0:40"
    assert m.lines(130.0)[0].text == "Bom 0:10"


def test_timer_disappears_at_zero():
    m = OverlayModel()
    m.apply([_timer(5)], now=0.0)
    assert m.lines(4.9)
    assert m.lines(5.0) == []


def test_text_without_ttl_stays():
    m = OverlayModel()
    m.apply([_text("dịch: vào A")], now=0.0)
    assert m.lines(9999.0)[0].text == "dịch: vào A"


def test_text_with_ttl_expires():
    m = OverlayModel()
    m.apply([_text("ngắn", ttl=3)], now=10.0)
    assert m.lines(12.0)
    assert m.lines(13.0) == []


def test_clear_removes_everything():
    m = OverlayModel()
    m.apply([_timer(40), _text("a")], now=0.0)
    m.apply([DrawAction("clear")], now=1.0)
    assert m.lines(1.0) == []


def test_same_timer_replaces_not_stacks():
    m = OverlayModel()
    m.apply([_timer(40)], now=0.0)
    m.apply([_timer(20)], now=1.0)
    lines = m.lines(1.0)
    assert len(lines) == 1 and lines[0].text == "Bom 0:20"


def test_caps_number_of_lines():
    m = OverlayModel()
    m.apply([_text(f"dòng {i}") for i in range(MAX_LINES + 4)], now=0.0)
    assert len(m.lines(0.0)) == MAX_LINES


def test_active_flag():
    m = OverlayModel()
    assert not m.active(0.0)
    m.apply([_text("a", ttl=1)], now=0.0)
    assert m.active(0.5)
    assert not m.active(2.0)


def test_ignores_non_action_values():
    m = OverlayModel()
    m.apply(["rác", None, 42], now=0.0)
    assert m.lines(0.0) == []
