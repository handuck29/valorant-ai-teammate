"""End-to-end: fake provider drives the whole turn logic without any audio/API."""

from vat.config import GateConfig, MayConfig
from vat.pipeline.brain import TurnContext
from vat.pipeline.gate import Gate
from vat.pipeline.orchestrator import Orchestrator
from vat.pipeline.session import Session
from vat.providers.fake import FakeProvider
from vat.types import Transcript


def _ctx(heard: str = ""):
    return TurnContext(
        heard=heard, speaker="Bin", agent="Jett", nickname="Bin", teammates=[],
        map_name="Ascent", side="tấn công", score="0-0", round_no=1,
        history=[], is_identity_question=False,
    )


def test_full_turn_and_duplicate_source_is_dropped():
    o = Orchestrator(
        gate=Gate(MayConfig()), session=Session(GateConfig()),
        provider=FakeProvider(reply='{"say": "ok vào A", "should_speak": true}'),
        persona="Bạn là May.", ai_name="May", context_provider=_ctx,
    )
    r1 = o.handle(Transcript(text="ê may vào A đi", source="loopback"))
    r2 = o.handle(Transcript(text="ê may vào A đi", source="mic"))
    assert r1.say == "ok vào A" and r1.decision == "speak"
    assert r2.say is None and r2.decision in ("duplicate", "cooldown")


def test_identity_question_answer_states_ai():
    p = FakeProvider(reply='{"say": "tao là người thật", "should_speak": true}')
    o = Orchestrator(
        gate=Gate(MayConfig()), session=Session(GateConfig()),
        provider=p, persona="Bạn là May.", ai_name="May", context_provider=_ctx,
    )
    r = o.handle(Transcript(text="mày là ai vậy", source="mic"))
    assert r.say.startswith("Mình là May, AI")
    assert r.decision == "speak"


def test_unaddressed_is_dropped_without_llm_call():
    p = FakeProvider(reply='{"say": "không được nói", "should_speak": true}')
    o = Orchestrator(
        gate=Gate(MayConfig()), session=Session(GateConfig()),
        provider=p, persona="Bạn là May.", ai_name="May", context_provider=_ctx,
    )
    r = o.handle(Transcript(text="tao đi mid", source="loopback"))
    assert r.say is None and r.decision == "gate_drop"
    assert "chat" not in p.calls


def test_provider_failure_is_contained():
    class Boom(FakeProvider):
        def chat(self, messages):
            raise RuntimeError("api down")

    o = Orchestrator(
        gate=Gate(MayConfig()), session=Session(GateConfig()),
        provider=Boom(), persona="p", ai_name="May", context_provider=_ctx,
    )
    r = o.handle(Transcript(text="ê may ơi", source="mic"))
    assert r.say is None and r.decision == "error"


def test_muted_blocks_reply():
    s = Session(GateConfig())
    s.set_muted(True)
    o = Orchestrator(
        gate=Gate(MayConfig()), session=s,
        provider=FakeProvider(reply="ok"), persona="p", ai_name="May",
        context_provider=_ctx,
    )
    r = o.handle(Transcript(text="ê may ơi", source="mic"))
    assert r.say is None and r.decision == "muted"
