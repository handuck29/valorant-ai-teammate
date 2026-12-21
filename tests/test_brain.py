from vat.pipeline.brain import TurnContext, build_messages, parse_reply


def _ctx(**kw):
    base = dict(
        heard="ê may vào A đi",
        speaker="Bin",
        agent="Jett",
        nickname="Bin",
        teammates=["Bin", "Khoa"],
        map_name="Ascent",
        side="tấn công",
        score="3-2",
        round_no=6,
        history=[],
        is_identity_question=False,
    )
    base.update(kw)
    return TurnContext(**base)


def test_prompt_contains_context():
    msgs = build_messages(_ctx(), persona="Bạn là May.", ai_name="May")
    system = msgs[0]["content"]
    assert "Bạn là May." in system
    assert "Jett" in system and "Ascent" in system and "Bin" in system
    assert "JSON" in system
    assert msgs[-1]["role"] == "user" and "ê may vào A đi" in msgs[-1]["content"]


def test_prompt_includes_history():
    msgs = build_messages(
        _ctx(history=[("ê may", "sao")]), persona="p", ai_name="May"
    )
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]


def test_parse_json():
    r = parse_reply(
        '{"say": "ok vào A", "should_speak": true, "reason": "x"}',
        ai_name="May",
        is_identity_question=False,
    )
    assert r.say == "ok vào A" and r.should_speak


def test_parse_markdown_fenced():
    r = parse_reply(
        '```json\n{"say": "ok", "should_speak": true}\n```',
        ai_name="May",
        is_identity_question=False,
    )
    assert r.say == "ok"


def test_parse_prose_falls_back():
    r = parse_reply("Vào A đi, tao cover.", ai_name="May", is_identity_question=False)
    assert r.say == "Vào A đi, tao cover."
    assert r.should_speak


def test_parse_empty_suppresses():
    r = parse_reply(
        '{"say": "", "should_speak": true}', ai_name="May", is_identity_question=False
    )
    assert r.should_speak is False


def test_should_speak_false_honoured():
    r = parse_reply(
        '{"say": "ok", "should_speak": false}', ai_name="May", is_identity_question=False
    )
    assert r.should_speak is False


def test_caps_to_15_words():
    long = " ".join(["chữ"] * 30)
    r = parse_reply(long, ai_name="May", is_identity_question=False)
    assert len(r.say.split()) <= 15


def test_identity_forced():
    r = parse_reply("tao là người thật", ai_name="May", is_identity_question=True)
    assert r.say.startswith("Mình là May, AI")
