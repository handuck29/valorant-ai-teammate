"""Lệnh "May ơi nói với đội …": nhận diện + orchestration + câu tiếng Anh."""

import pytest

from vat.config import AppConfig, GateConfig, MayConfig
from vat.pipeline.brain import (
    RELAY_INSTRUCTION,
    TurnContext,
    build_relay_messages,
    parse_relay_reply,
)
from vat.pipeline.gate import Gate
from vat.pipeline.orchestrator import Orchestrator
from vat.pipeline.relay import (
    RELAY_EMPTY_REPLY,
    RelayCommand,
    detect_relay_command,
)
from vat.pipeline.session import Session
from vat.providers.fake import FakeProvider
from vat.types import Transcript


@pytest.mark.parametrize(
    "text,content,matched",
    [
        ("May ơi nói với đội địch ở A", "dich o a", ("noi", "voi", "doi")),
        ("may oi noi voi doi: dich o a", "dich o a", ("noi", "voi", "doi")),
        ("May ơi nói cho đội một tiếng", "mot tieng", ("noi", "cho", "doi")),
        ("May ơi nhắn với đội là bom 40 giây", "bom 40 giay", ("nhan", "voi", "doi")),
        ("May ơi nhắn đội địch mid", "dich mid", ("nhan", "doi")),
        ("May ơi báo đội xả A", "xa a", ("bao", "doi")),
        ("May ơi báo cho team rotate B", "rotate b", ("bao", "cho", "team")),
        ("May tell the team B is clear", "b is clear", ("tell", "the", "team")),
        ("May say to the team enemy mid", "enemy mid", ("say", "to", "the", "team")),
        # Trailing "đó" ("ở đó") is content, not filler.
        ("May ơi nói với đội địch ở đó", "dich o do", ("noi", "voi", "doi")),
    ],
)
def test_detect_relay_with_content(text, content, matched):
    cmd = detect_relay_command(text)
    assert cmd is not None
    assert cmd.has_content and cmd.content == content and cmd.matched == matched


@pytest.mark.parametrize(
    "text,matched",
    [
        ("May ơi nói với đội", ("noi", "voi", "doi")),
        ("May ơi nói với đội nhé", ("noi", "voi", "doi")),
        ("May ơi nhắn đội đi", ("nhan", "doi")),
        ("May ơi báo đội rồi", ("bao", "doi")),
        ("May ơi báo team nha", ("bao", "team")),
    ],
)
def test_detect_relay_without_content(text, matched):
    cmd = detect_relay_command(text)
    assert cmd is not None and cmd.matched == matched
    assert not cmd.has_content


@pytest.mark.parametrize(
    "text",
    [
        "May ơi vào A đi",
        "May ơi bom 40 giây",
        "May ơi đội nhắn gì?",
        "May ơi dịch câu này",
        "May ơi xem màn hình",
        "hôm nay trời đẹp quá",
        "",
        "   ",
    ],
)
def test_normal_talk_is_not_relay(text):
    assert detect_relay_command(text) is None


def test_relay_command_has_content_property():
    assert RelayCommand(content="a").has_content
    assert not RelayCommand().has_content


def _orch(cfg=None, provider=None, clock=None):
    cfg = cfg or AppConfig()
    gate = Gate(cfg.may)
    gate.set_context(nickname="Bin")
    session = Session(GateConfig(cooldown_s=0.0, max_per_10min=100))
    provider = provider or FakeProvider(
        reply='{"say": "Enemy at A, rotate now.", "should_speak": true, "reason": "translated"}'
    )
    now = [100.0]
    orch = Orchestrator(
        gate=gate,
        session=session,
        provider=provider,
        persona="Bạn là May, AI nói qua mic.",
        ai_name="May",
        context_provider=lambda: TurnContext(nickname="Bin", agent="Jett", map_name="Ascent"),
        clock=(lambda: now[0]) if clock is None else clock,
        config_provider=lambda: cfg,
    )
    return orch, provider, now, gate, session


def test_relay_speaks_english_sentence_and_uses_relay_prompt():
    orch, provider, *_ = _orch()
    r = orch.handle(Transcript(text="May ơi nói với đội địch ở A", source="loopback"))
    assert r.decision == "speak"
    assert r.say == "Enemy at A, rotate now."
    assert r.reason.startswith("relay")
    assert "chat" in provider.calls
    system = provider.last_messages[0]["content"]
    assert RELAY_INSTRUCTION in system
    assert "Bạn là May, AI nói qua mic." in system
    # The full Vietnamese utterance (with diacritics) reaches the LLM.
    assert provider.last_messages[1] == {
        "role": "user",
        "content": "May ơi nói với đội địch ở A",
    }


def test_relay_empty_content_uses_canned_reply_without_llm():
    orch, provider, *_ = _orch()
    r = orch.handle(Transcript(text="May ơi nói với đội", source="loopback"))
    assert r.say == RELAY_EMPTY_REPLY
    assert r.decision == "relay_empty"
    assert "chat" not in provider.calls


def test_relay_requires_gate_call_by_name():
    orch, provider, *_ = _orch()
    r = orch.handle(Transcript(text="nói với đội địch ở A", source="loopback"))
    assert r.decision == "gate_drop" and r.say is None
    assert "chat" not in provider.calls


def test_relay_suppressed_when_model_says_should_not_speak():
    provider = FakeProvider(
        reply='{"say": "Enemy A", "should_speak": false, "reason": "unclear"}'
    )
    orch, provider, *_ = _orch(provider=provider)
    r = orch.handle(Transcript(text="May ơi nói với đội địch ở A", source="loopback"))
    assert r.decision == "suppressed" and r.say is None


def test_relay_empty_json_reply_is_suppressed():
    provider = FakeProvider(reply='{"say": "", "should_speak": false, "reason": "empty"}')
    orch, provider, *_ = _orch(provider=provider)
    r = orch.handle(Transcript(text="May ơi nói với đội địch ở A", source="loopback"))
    assert r.decision == "suppressed" and r.say is None


def test_relay_provider_error_is_contained():
    class Boom(FakeProvider):
        def chat(self, messages):
            raise RuntimeError("API sập")

    orch, provider, *_ = _orch(provider=Boom())
    r = orch.handle(Transcript(text="May ơi nói với đội địch ở A", source="loopback"))
    assert r.decision == "error" and r.say is None and "API sập" in r.reason


def test_relay_prose_reply_is_capped_at_15_words():
    long_en = " ".join(["word"] * 30)
    provider = FakeProvider(reply=long_en)
    orch, provider, *_ = _orch(provider=provider)
    r = orch.handle(Transcript(text="May ơi nói với đội địch ở A", source="loopback"))
    assert r.decision == "speak" and len(r.say.split()) == 15


def test_relay_identity_question_forces_english_ai_disclosure():
    provider = FakeProvider(
        reply='{"say": "May is a real human.", "should_speak": true}'
    )
    orch, provider, *_ = _orch(provider=provider)
    r = orch.handle(
        Transcript(text="May ơi nói với đội mày là ai", source="loopback")
    )
    assert r.decision == "speak"
    assert "AI" in r.say and "human" not in r.say.lower()
    assert r.say == "May is an AI."


def test_relay_identity_answer_kept_when_it_already_discloses_ai():
    provider = FakeProvider(
        reply='{"say": "May here, I am an AI.", "should_speak": true}'
    )
    orch, provider, *_ = _orch(provider=provider)
    r = orch.handle(
        Transcript(text="May ơi nói với đội mày là ai", source="loopback")
    )
    assert r.say == "May here, I am an AI."


def test_normal_question_without_relay_command_stays_vietnamese_path():
    provider = FakeProvider(reply='{"say": "Có địch ở A.", "should_speak": true}')
    orch, provider, *_ = _orch(provider=provider)
    r = orch.handle(Transcript(text="May ơi địch ở đâu", source="loopback"))
    assert r.decision == "speak" and r.say == "Có địch ở A."
    assert RELAY_INSTRUCTION not in provider.last_messages[0]["content"]


def test_explicit_relay_wins_even_when_text_mentions_screen():
    provider = FakeProvider(
        reply='{"say": "Enemy on screen, A site.", "should_speak": true}'
    )
    cfg = AppConfig()
    cfg.vision.enabled = True
    orch, provider, *_ = _orch(cfg=cfg, provider=provider)
    r = orch.handle(
        Transcript(text="May ơi nói với đội địch đang ở trên màn hình", source="loopback")
    )
    assert r.decision == "speak"
    assert r.reason.startswith("relay")
    assert "chat_image" not in provider.calls


def test_relay_respects_session_cooldown():
    cfg = AppConfig()
    gate = Gate(cfg.may)
    gate.set_context(nickname="Bin")
    session = Session(GateConfig(cooldown_s=2.5, max_per_10min=100))
    provider = FakeProvider(reply='{"say": "Enemy A.", "should_speak": true}')
    now = [10.0]
    orch = Orchestrator(
        gate=gate,
        session=session,
        provider=provider,
        persona="p",
        ai_name="May",
        context_provider=lambda: TurnContext(nickname="Bin"),
        clock=lambda: now[0],
        config_provider=lambda: cfg,
    )
    assert orch.handle(Transcript(text="May ơi nói với đội địch A", source="loopback")).decision == "speak"
    now[0] = 11.0
    r = orch.handle(Transcript(text="May ơi nói với đội bom B", source="loopback"))
    assert r.decision == "cooldown" and r.say is None
    assert provider.calls.count("chat") == 1


def test_build_relay_messages_contains_instruction_context_and_user():
    ctx = TurnContext(nickname="Bin", agent="Jett", map_name="Ascent")
    msgs = build_relay_messages(
        ctx, "PERSONA", "May", heard="May ơi nói với đội địch ở A"
    )
    assert [m["role"] for m in msgs] == ["system", "user"]
    system = msgs[0]["content"]
    assert "PERSONA" in system and RELAY_INSTRUCTION in system
    assert "Ascent" in system and "Bin" in system
    assert msgs[1]["content"] == "May ơi nói với đội địch ở A"


def test_build_relay_messages_falls_back_to_ctx_heard():
    ctx = TurnContext(heard="May ơi nói với đội x", nickname="Bin")
    msgs = build_relay_messages(ctx, "P", "May")
    assert msgs[1]["content"] == "May ơi nói với đội x"


def test_relay_instruction_demands_short_english_and_no_tactics():
    assert "TIẾNG ANH" in RELAY_INSTRUCTION
    assert "15 từ" in RELAY_INSTRUCTION
    assert "KHÔNG" in RELAY_INSTRUCTION and "AI" in RELAY_INSTRUCTION
    assert "JSON" in RELAY_INSTRUCTION


@pytest.mark.parametrize(
    "raw,expected",
    [
        ('{"say": "Enemy A.", "should_speak": true}', "Enemy A."),
        ("Enemy A.", "Enemy A."),
        ('{"should_speak": false, "say": "X"}', "X"),
        ('{"say": "", "should_speak": false}', ""),
    ],
)
def test_parse_relay_reply_basic(raw, expected):
    reply = parse_relay_reply(raw, ai_name="May", is_identity_question=False)
    assert reply.say == expected


def test_parse_relay_reply_caps_long_english_and_cleans_markdown():
    raw = "**" + " ".join(f"w{i}" for i in range(25)) + "**"
    reply = parse_relay_reply(raw, ai_name="May", is_identity_question=False)
    assert len(reply.say.split()) == 15 and "*" not in reply.say


@pytest.mark.parametrize(
    "raw,expected",
    [
        ('{"say": "May is an AI.", "should_speak": true}', "May is an AI."),
        ('{"say": "I am an AI, May.", "should_speak": true}', "I am an AI, May."),
        ('{"say": "May is a human.", "should_speak": true}', "May is an AI."),
        ('{"say": "May is not an AI.", "should_speak": true}', "May is an AI."),
        ('{"say": "Sure, May is AI and human too", "should_speak": true}', "May is an AI."),
        ('{"say": "May la AI", "should_speak": true}', "May la AI"),
        ('{"say": "May, an AI, says hi.", "should_speak": true}', "May, an AI, says hi."),
    ],
)
def test_parse_relay_reply_identity_guard(raw, expected):
    reply = parse_relay_reply(raw, ai_name="May", is_identity_question=True)
    assert reply.say == expected


def test_parse_relay_reply_empty_identity_question_is_empty():
    reply = parse_relay_reply(
        '{"say": "", "should_speak": false}', ai_name="May", is_identity_question=True
    )
    assert reply.say == "" and not reply.should_speak


def test_parse_relay_reply_uses_agent_name():
    reply = parse_relay_reply(
        '{"say": "I am a human.", "should_speak": true}',
        ai_name="Linh",
        is_identity_question=True,
    )
    assert reply.say == "Linh is an AI."
