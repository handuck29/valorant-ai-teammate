"""LLM chỉ được vẽ những gì đã kiểm tra: thời gian, chữ, xoá."""

import pytest

from vat.draw.commands import (
    MAX_ACTIONS,
    MAX_SECONDS,
    DrawAction,
    parse_action,
    parse_actions,
    real_actions,
    wants_clear,
)


def test_parse_timer():
    a = parse_action({"type": "timer", "seconds": 45, "label": "Bom"})
    assert a.kind == "timer" and a.seconds == 45 and a.label == "Bom"


def test_timer_clamped_to_max():
    a = parse_action({"type": "timer", "seconds": 99999})
    assert a.seconds == MAX_SECONDS


def test_timer_too_short_rejected():
    assert parse_action({"type": "timer", "seconds": 0}) is None
    assert parse_action({"type": "timer", "seconds": -5}) is None


def test_timer_non_numeric_rejected():
    assert parse_action({"type": "timer", "seconds": "sắp nổ"}) is None


def test_parse_text():
    a = parse_action({"type": "text", "text": "  dịch:   vào A  ", "ttl_s": 8})
    assert a.text == "dịch: vào A" and a.ttl_s == 8


def test_text_empty_rejected():
    assert parse_action({"type": "text", "text": "   "}) is None


def test_unknown_kind_rejected():
    assert parse_action({"type": "aimbot"}) is None
    assert parse_action({"type": ""}) is None
    assert parse_action("timer") is None


def test_text_is_length_limited():
    a = parse_action({"type": "text", "text": "x" * 500})
    assert len(a.text) <= 160


def test_clear():
    assert parse_action({"type": "clear"}).kind == "clear"
    assert wants_clear([parse_action({"type": "clear"})])


def test_parse_actions_caps_count():
    raw = [{"type": "text", "text": str(i)} for i in range(10)]
    assert len(parse_actions(raw)) == MAX_ACTIONS


def test_parse_actions_drops_garbage():
    raw = [{"type": "text", "text": "ok"}, "rác", {"type": "hack"}]
    got = parse_actions(raw)
    assert len(got) == 1 and got[0].text == "ok"


def test_parse_actions_accepts_single_object():
    assert len(parse_actions({"type": "text", "text": "a"})) == 1


def test_real_actions_excludes_clear():
    actions = [DrawAction("clear"), DrawAction("text", text="a")]
    assert [a.kind for a in real_actions(actions)] == ["text"]
