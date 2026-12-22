"""Lệnh xem màn hình: nhận diện ý định + giới hạn tần suất."""

import pytest

from vat.vision.intent import (
    KIND_DESCRIBE,
    KIND_READ_CHAT,
    KIND_TRANSLATE,
    detect_screen_intent,
)
from vat.vision.limiter import VisionLimiter
from vat.vision.replies import (
    VISION_BLACK_FRAME_REPLY,
    VISION_COOLDOWN_REPLY,
    VISION_DISABLED_REPLY,
    VISION_ERROR_REPLY,
    VISION_LIMIT_REPLY,
    VISION_UNCLEAR_REPLY,
)


@pytest.mark.parametrize(
    "text",
    [
        "May ơi xem màn hình",
        "may oi xem man hinh",
        "May ơi xem mày hình",  # STT nghe nhầm "màn hình"
        "May ơi trên màn hình có gì?",
        "May ơi màn hình có gì vậy",
        "ê may nhìn màn hình xem",
        "what's on screen",
    ],
)
def test_describe_requests(text):
    intent = detect_screen_intent(text)
    assert intent is not None and intent.kind == KIND_DESCRIBE


@pytest.mark.parametrize(
    "text",
    [
        "May ơi dịch chữ trên màn hình",
        "May ơi dịch màn hình",
        "May ơi xem màn hình rồi dịch giúp",
        "May ơi dịch chat trên màn hình",
        "May ơi dịch đội chat giùm",
        "translate the text on screen",
    ],
)
def test_translate_requests(text):
    intent = detect_screen_intent(text)
    assert intent is not None and intent.kind == KIND_TRANSLATE


@pytest.mark.parametrize(
    "text",
    [
        "May ơi đội nhắn gì?",
        "May ơi đội nhắn gì không",
        "May ơi có ai nhắn gì không",
        "May ơi đọc chat giùm",
        "May ơi chat nói gì vậy",
        "May ơi có tin nhắn gì không",
        "May ơi đọc tin nhắn",
        "May ơi xem chat",
    ],
)
def test_team_chat_requests(text):
    intent = detect_screen_intent(text)
    assert intent is not None and intent.kind == KIND_READ_CHAT


def test_more_specific_pattern_is_recorded():
    intent = detect_screen_intent("May ơi trên màn hình có gì thế")
    assert intent is not None
    assert intent.matched == ("man", "hinh", "co", "gi")


@pytest.mark.parametrize(
    "text",
    [
        "ê may vào A đi",
        "May ơi bom 40 giây",
        "May ơi địch ở B",
        "May ơi dịch câu này",
        "May ơi nói với đội: địch ở A",
        "hôm nay trời đẹp quá",
        "",
        "   ",
    ],
)
def test_normal_chatter_is_not_screen_intent(text):
    assert detect_screen_intent(text) is None


def test_all_canned_vision_replies_are_short_vietnamese():
    for line in (
        VISION_DISABLED_REPLY,
        VISION_COOLDOWN_REPLY,
        VISION_LIMIT_REPLY,
        VISION_ERROR_REPLY,
        VISION_BLACK_FRAME_REPLY,
        VISION_UNCLEAR_REPLY,
    ):
        assert line.strip()
        assert len(line.split()) <= 15


def test_limiter_cooldown_and_note():
    lim = VisionLimiter()
    assert lim.check(100.0, 0, cooldown_s=5.0, max_per_match=20) is None
    lim.note(100.0, 0)
    assert lim.count == 1
    assert lim.check(104.9, 0, cooldown_s=5.0, max_per_match=20) == "cooldown"
    assert lim.check(105.0, 0, cooldown_s=5.0, max_per_match=20) is None


def test_limiter_zero_cooldown_allows_every_turn():
    lim = VisionLimiter()
    lim.note(10.0, 0)
    assert lim.check(10.0, 0, cooldown_s=0.0, max_per_match=20) is None


def test_limiter_per_match_cap_zero_means_unlimited():
    lim = VisionLimiter()
    for i in range(30):
        assert lim.check(float(i), 0, cooldown_s=0.0, max_per_match=0) is None
        lim.note(float(i), 0)
    assert lim.count == 30


def test_limiter_hits_max_per_match():
    lim = VisionLimiter()
    lim.note(1.0, 0)
    lim.note(2.0, 0)
    assert lim.check(3.0, 0, cooldown_s=0.0, max_per_match=2) == "limit"


def test_limiter_resets_on_new_match_epoch():
    lim = VisionLimiter()
    lim.note(1.0, 0)
    lim.note(2.0, 0)
    assert lim.check(3.0, 1, cooldown_s=0.0, max_per_match=2) is None
    assert lim.count == 0
    lim.note(4.0, 1)
    assert lim.count == 1
    # Cooldown from the previous match must not leak into the new one.
    assert lim.check(4.5, 1, cooldown_s=5.0, max_per_match=2) == "cooldown"
