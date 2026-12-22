from vat.config import GateConfig, MayConfig
from vat.pipeline.brain import TurnContext
from vat.pipeline.gate import Gate
from vat.pipeline.orchestrator import Orchestrator
from vat.pipeline.session import Session
from vat.providers.fake import FakeProvider
from vat.types import Transcript


def _ctx():
    return TurnContext(
        heard="",
        speaker=None,
        agent="Jett",
        nickname="Bin",
        teammates=[],
        map_name="Ascent",
        side="tấn công",
        score="0-0",
        round_no=1,
        history=[],
        is_identity_question=False,
    )


def _orch(reply="ok vào A", clock=None):
    kwargs = {}
    if clock is not None:
        kwargs["clock"] = clock
    return Orchestrator(
        gate=Gate(MayConfig()),
        session=Session(GateConfig()),
        provider=FakeProvider(reply=reply),
        persona="Bạn là May.",
        ai_name="May",
        context_provider=_ctx,
        **kwargs,
    )


def test_ignores_unaddressed_speech():
    o = _orch()
    r = o.handle(Transcript(text="tao đi mid", source="loopback"))
    assert r.say is None and r.decision == "gate_drop"


def test_answers_when_named():
    o = _orch()
    r = o.handle(Transcript(text="ê may vào A đi", source="loopback"))
    assert r.say == "ok vào A" and r.decision == "speak"


def test_second_turn_blocked_by_cooldown():
    o = _orch()
    o.handle(Transcript(text="ê may vào A đi", source="loopback"))
    r = o.handle(Transcript(text="ê may nói lại đi", source="mic"))
    assert r.say is None and r.decision == "cooldown"


def test_identity_question_forces_disclosure():
    o = _orch(reply="tao là người thật")
    r = o.handle(Transcript(text="may là ai vậy", source="loopback"))
    assert r.say.startswith("Mình là May, AI")


def test_provider_error_is_contained():
    class Boom(FakeProvider):
        def chat(self, messages):
            raise RuntimeError("api down")

    o = Orchestrator(
        gate=Gate(MayConfig()),
        session=Session(GateConfig()),
        provider=Boom(),
        persona="p",
        ai_name="May",
        context_provider=_ctx,
    )
    r = o.handle(Transcript(text="ê may ơi", source="mic"))
    assert r.say is None and r.decision == "error"


def test_empty_transcript_ignored():
    o = _orch()
    assert o.handle(Transcript(text="   ", source="mic")).decision == "empty"


def test_duplicate_across_sources():
    o = _orch()
    first = o.handle(Transcript(text="ê may vào A đi", source="mic"))
    second = o.handle(Transcript(text="Ê May vào A đi!", source="loopback"))
    assert first.decision == "speak"
    assert second.decision == "duplicate"


def test_muted_drops():
    o = _orch()
    o.session.set_muted(True)
    assert o.handle(Transcript(text="ê may ơi", source="mic")).decision == "muted"


def test_interrupt_passthrough():
    o = _orch()
    assert o.interrupt_if_needed(ai_speaking=True, voice_active_s=0.4)
    assert not o.interrupt_if_needed(ai_speaking=False, voice_active_s=0.4)


def test_draw_actions_reach_the_result():
    class DrawingProvider(FakeProvider):
        def chat(self, messages):
            return (
                '{"say": "bom 40 giây", "should_speak": true, '
                '"draw": [{"type": "timer", "seconds": 40, "label": "Bom"}]}'
            )

    o = _orch()
    o.provider = DrawingProvider()
    r = o.handle(Transcript(text="ê may bom nổ mấy giây", source="loopback"))
    assert r.decision == "speak"
    assert r.draw and r.draw[0].seconds == 40


def test_draw_only_reply_is_not_dropped():
    class SilentDraw(FakeProvider):
        def chat(self, messages):
            return '{"say": "", "should_speak": false, "draw": [{"type": "text", "text": "A"}]}'

    o = _orch()
    o.provider = SilentDraw()
    r = o.handle(Transcript(text="ê may dịch chữ kia", source="loopback"))
    assert r.decision == "draw"
    assert r.say is None and len(r.draw) == 1
