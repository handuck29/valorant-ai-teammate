"""Lượt xem màn hình trong Orchestrator: disabled/canned, capture, cooldown, limit, lỗi."""

from vat.config import AppConfig, GateConfig, MayConfig
from vat.pipeline.brain import TurnContext
from vat.pipeline.gate import Gate
from vat.pipeline.orchestrator import Orchestrator
from vat.pipeline.session import Session
from vat.providers.base import ProviderError
from vat.providers.fake import FakeProvider
from vat.types import Transcript
from vat.vision.capture import BlackFrameError, CaptureUnavailable, ScreenFrame
from vat.vision.replies import (
    VISION_BLACK_FRAME_REPLY,
    VISION_COOLDOWN_REPLY,
    VISION_DISABLED_REPLY,
    VISION_ERROR_REPLY,
    VISION_LIMIT_REPLY,
    VISION_UNCLEAR_REPLY,
)

FAKE_JPEG = b"\xff\xd8\xff\xe0test-jpeg-bytes\xff\xd9"
REQUEST = "May ơi xem màn hình"


class _Clock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class _Capture:
    def __init__(self, frame: ScreenFrame | None = None, error: Exception | None = None):
        self.frame = frame or ScreenFrame(jpeg=FAKE_JPEG, width=640, height=360, backend="fake")
        self.error = error
        self.calls: list[dict] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.frame


class _BillingProvider(FakeProvider):
    def chat(self, messages):
        self.last_usage = {"prompt_tokens": 100, "completion_tokens": 20}
        return super().chat(messages)

    def chat_image(self, messages, image_jpeg, *, model="", detail="auto"):
        self.last_usage = {"prompt_tokens": 900, "completion_tokens": 20}
        return super().chat_image(messages, image_jpeg, model=model, detail=detail)


def _cfg(**vision):
    cfg = AppConfig()
    for key, value in vision.items():
        setattr(cfg.vision, key, value)
    return cfg


def _orch(
    cfg: AppConfig | None = None,
    *,
    provider: FakeProvider | None = None,
    capture: _Capture | None = None,
    clock: _Clock | None = None,
    session: Session | None = None,
    cooldown_s: float = 0.0,
):
    cfg = cfg or _cfg()
    clock = clock or _Clock()
    gate = Gate(cfg.may)
    gate.set_context(nickname="Bin")
    session = session or Session(
        GateConfig(cooldown_s=cooldown_s, max_per_10min=100)
    )
    provider = provider or _BillingProvider(
        reply="ok",
        image_reply='{"say": "Có ba địch ở A.", "should_speak": true, "reason": "ok"}',
    )
    capture = capture or _Capture()
    orch = Orchestrator(
        gate=gate,
        session=session,
        provider=provider,
        persona="Bạn là May, AI nói qua mic.",
        ai_name="May",
        context_provider=lambda: TurnContext(nickname="Bin", agent="Jett", map_name="Ascent"),
        clock=clock,
        config_provider=lambda: cfg,
        capture=capture,
    )
    return orch, provider, capture, clock, cfg, session


def test_disabled_returns_canned_reply_without_capture_or_llm():
    orch, provider, capture, *_ = _orch(_cfg(enabled=False))
    provider.last_usage = {"prompt_tokens": 999}
    r = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert r.say == VISION_DISABLED_REPLY
    assert r.decision == "vision_disabled" and r.reason == "vision_off"
    assert capture.calls == [] and provider.image_calls == []
    assert "chat" not in provider.calls
    # A canned reply must not be billed with the previous turn's tokens.
    assert provider.last_usage == {}


def test_disabled_reply_still_respects_gate_and_mute():
    orch, provider, capture, *_ = _orch(_cfg(enabled=False))
    no_name = orch.handle(Transcript(text="xem màn hình", source="loopback"))
    assert no_name.decision == "gate_drop" and no_name.say is None
    orch.session.set_muted(True)
    muted = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert muted.decision == "muted" and muted.say is None
    assert capture.calls == [] and provider.image_calls == []


def test_enabled_capture_and_vision_call():
    cfg = _cfg(
        enabled=True, model="vision-x", detail="low", max_width=800, jpeg_quality=70
    )
    orch, provider, capture, *_ = _orch(cfg)
    r = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert r.say == "Có ba địch ở A."
    assert r.decision == "vision" and r.reason.startswith("describe")
    assert capture.calls == [{"max_width": 800, "quality": 70}]
    assert len(provider.image_calls) == 1
    call = provider.image_calls[0]
    assert call["image"] == FAKE_JPEG
    assert call["model"] == "vision-x" and call["detail"] == "low"
    assert "chat" not in provider.calls
    assert provider.last_usage["prompt_tokens"] == 900
    system = provider.last_image_messages[0]["content"]
    assert "KHÔNG ĐÁNG TIN CẬY" in system
    assert REQUEST in provider.last_image_messages[1]["content"]


def test_translate_and_chat_intents_reach_vision_prompt():
    cfg = _cfg(enabled=True, cooldown_s=0.0)
    clock = _Clock(100.0)
    orch, provider, capture, *_ = _orch(cfg, clock=clock)
    r1 = orch.handle(Transcript(text="May ơi dịch chữ trên màn hình", source="loopback"))
    assert r1.decision == "vision" and r1.reason.startswith("translate")
    assert "dịch" in provider.last_image_messages[0]["content"].lower()
    clock.now = 103.0
    r2 = orch.handle(Transcript(text="May ơi đội nhắn gì?", source="mic"))
    assert r2.decision == "vision" and r2.reason.startswith("read_chat")
    assert "tin nhắn" in provider.last_image_messages[0]["content"].lower()
    assert len(capture.calls) == 2


def test_cooldown_returns_canned_reply_and_skips_capture():
    cfg = _cfg(enabled=True, cooldown_s=5.0)
    clock = _Clock(100.0)
    orch, provider, capture, *_ = _orch(cfg, clock=clock)
    first = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert first.decision == "vision"
    clock.now = 102.5
    second = orch.handle(Transcript(text=REQUEST, source="mic"))
    assert second.say == VISION_COOLDOWN_REPLY
    assert second.decision == "vision_cooldown" and second.reason == "cooldown"
    assert len(capture.calls) == 1 and len(provider.image_calls) == 1
    clock.now = 105.0
    third = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert third.decision == "vision" and len(capture.calls) == 2


def test_per_match_limit_and_reset_on_new_match():
    cfg = _cfg(enabled=True, max_per_match=2, cooldown_s=0.0)
    clock = _Clock(10.0)
    orch, provider, capture, _, _, session = _orch(cfg, clock=clock)
    assert orch.handle(Transcript(text=REQUEST, source="loopback")).decision == "vision"
    clock.now = 12.5
    assert orch.handle(Transcript(text=REQUEST, source="mic")).decision == "vision"
    clock.now = 15.0
    third = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert third.say == VISION_LIMIT_REPLY and third.decision == "vision_limit"
    assert len(capture.calls) == 2
    session.begin_match()  # new match resets the vision counter
    clock.now = 18.0
    fourth = orch.handle(Transcript(text=REQUEST, source="mic"))
    assert fourth.decision == "vision" and len(capture.calls) == 3


def test_black_frame_uses_specific_canned_reply_and_does_not_call_llm():
    cfg = _cfg(enabled=True)
    capture = _Capture(error=BlackFrameError("toàn màu đen"))
    orch, provider, capture, *_ = _orch(cfg, capture=capture)
    r = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert r.say == VISION_BLACK_FRAME_REPLY
    assert r.decision == "vision_error" and "đen" in r.reason
    assert provider.image_calls == []
    assert orch.vision_limiter.count == 0


def test_capture_unavailable_returns_canned_error():
    cfg = _cfg(enabled=True)
    capture = _Capture(error=CaptureUnavailable("headless"))
    orch, provider, capture, *_ = _orch(cfg, capture=capture)
    r = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert r.say == VISION_ERROR_REPLY and r.decision == "vision_error"
    assert "headless" in r.reason and provider.image_calls == []
    assert orch.vision_limiter.count == 0


def test_unexpected_capture_exception_is_contained():
    cfg = _cfg(enabled=True)

    def boom(**_kwargs):
        raise RuntimeError("driver crash")

    orch, provider, *_ = _orch(cfg)
    orch._capture = boom
    r = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert r.say == VISION_ERROR_REPLY and r.decision == "vision_error"
    assert "driver crash" in r.reason


def test_provider_error_returns_canned_error_and_counts_capture():
    cfg = _cfg(enabled=True, cooldown_s=5.0)
    provider = _BillingProvider(
        image_error=ProviderError("Gọi model xem hình thất bại: chọn model vision")
    )
    clock = _Clock(50.0)
    orch, provider, capture, *_ = _orch(cfg, provider=provider, clock=clock)
    r = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert r.say == VISION_ERROR_REPLY and r.decision == "vision_error"
    assert "model vision" in r.reason
    assert "model vision" not in r.say  # raw provider text is logged, not spoken
    assert orch.vision_limiter.count == 1
    clock.now = 52.5
    again = orch.handle(Transcript(text=REQUEST, source="mic"))
    assert again.decision == "vision_cooldown"
    assert len(capture.calls) == 1 and len(provider.image_calls) == 1


def test_identity_guard_still_applies_to_vision_answer():
    cfg = _cfg(enabled=True)
    provider = FakeProvider(
        reply="ok",
        image_reply='{"say": "Tao là người thật.", "should_speak": true}',
    )
    orch, provider, capture, *_ = _orch(cfg, provider=provider)
    r = orch.handle(Transcript(text="May ơi xem màn hình, mày là ai?", source="loopback"))
    assert r.decision == "vision"
    assert r.say.startswith("Mình là May, AI")
    assert "người thật" not in r.say


def test_prose_vision_reply_is_cleaned_and_capped():
    cfg = _cfg(enabled=True)
    long_prose = "Trên màn hình " + " ".join(["chữ"] * 40)
    provider = FakeProvider(reply="ok", image_reply=long_prose)
    orch, provider, *_ = _orch(cfg, provider=provider)
    r = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert r.decision == "vision" and len(r.say.split()) <= 15
    assert r.say.startswith("Trên màn hình")


def test_empty_vision_reply_returns_unclear_canned_reply():
    cfg = _cfg(enabled=True)
    provider = FakeProvider(
        reply="ok",
        image_reply='{"say": "", "should_speak": false, "reason": "blurry"}',
    )
    orch, provider, *_ = _orch(cfg, provider=provider)
    r = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert r.say == VISION_UNCLEAR_REPLY and r.decision == "vision_error"
    assert r.reason == "blurry"
    assert orch.vision_limiter.count == 1


def test_should_speak_false_with_text_is_suppressed():
    cfg = _cfg(enabled=True)
    provider = FakeProvider(
        reply="ok",
        image_reply='{"say": "Có địch.", "should_speak": false}',
    )
    orch, provider, *_ = _orch(cfg, provider=provider)
    r = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert r.decision == "suppressed" and r.say is None
    assert orch.vision_limiter.count == 1


def test_dashboard_toggle_takes_effect_without_restart():
    cfg = _cfg(enabled=False)
    orch, provider, capture, *_ = _orch(cfg)
    assert orch.handle(Transcript(text=REQUEST, source="loopback")).decision == "vision_disabled"
    cfg.vision.enabled = True
    r = orch.handle(Transcript(text=REQUEST, source="loopback"))
    assert r.decision == "vision" and len(capture.calls) == 1


def test_vision_success_also_respects_session_cooldown():
    cfg = _cfg(enabled=True)
    orch, provider, capture, clock, *_ = _orch(cfg, cooldown_s=2.5)
    assert orch.handle(Transcript(text=REQUEST, source="loopback")).decision == "vision"
    clock.now += 2.2
    r = orch.handle(Transcript(text=REQUEST, source="mic"))
    assert r.decision == "cooldown" and r.say is None
    assert len(capture.calls) == 1
