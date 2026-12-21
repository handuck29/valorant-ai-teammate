from vat.pipeline.identity_guard import enforce_identity, is_identity_question


def test_detects_question():
    assert is_identity_question("mày là ai vậy")
    assert is_identity_question("bot à")
    assert not is_identity_question("vào A đi")


def test_forces_disclosure():
    out = enforce_identity("Tao là người mà", is_question=True, ai_name="May")
    assert out.startswith("Mình là May, AI")


def test_keeps_good_reply():
    out = enforce_identity("Mình là May, AI nói qua mic.", is_question=True, ai_name="May")
    assert out == "Mình là May, AI nói qua mic."


def test_untouched_when_not_question():
    assert enforce_identity("ok vào A", is_question=False, ai_name="May") == "ok vào A"


def test_denial_is_replaced():
    out = enforce_identity("tao là người thật", is_question=True, ai_name="May")
    assert "người thật" not in out


def test_generic_answer_gets_disclosure_prefix():
    out = enforce_identity("May nè", is_question=True, ai_name="May")
    assert out.startswith("Mình là May, AI")
