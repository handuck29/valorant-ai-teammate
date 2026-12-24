import pytest
from vat.config import MayConfig
from vat.pipeline.gate import Gate


@pytest.fixture
def gate():
    return Gate(MayConfig())


def test_name_trigger(gate):
    assert gate.check("ê may ơi vào A đi").triggered


def test_variant_trigger(gate):
    assert gate.check("bé may ơi cứu tao").triggered


def test_no_false_positive_mai(gate):
    assert not gate.check("mai mốt tính sau").triggered


def test_no_false_positive_hai(gate):
    assert not gate.check("hai thằng kia đâu rồi").triggered


def test_no_false_positive_may_man(gate):
    assert not gate.check("may mắn thật").triggered


def test_no_substring_match(gate):
    assert not gate.check("thằng cha đó chơi hay vãi").triggered


def test_agent_and_nickname(gate):
    gate.set_context(agent="Jett", nickname="Bin")
    assert gate.check("jett ơi rotate đi").reason == "agent"
    assert gate.check("bin ơi mua súng").reason == "nickname"


def test_identity_beats_name(gate):
    assert gate.check("may là ai vậy").reason == "identity"


def test_may_ma_is_negative(gate):
    assert not gate.check("may mà tao không kịp").triggered


def test_teammate_reason(gate):
    gate.set_context(teammates=["Khoa"])
    assert gate.check("khoa ơi sang B").reason == "teammate"


def test_teammate_in_returns_configured_name(gate):
    gate.set_context(teammates=["Khoa", "Bin"])
    assert gate.teammate_in("khoa ơi sang B") == "Khoa"
    assert gate.teammate_in("ê bin mua súng") == "Bin"
    assert gate.teammate_in("may ơi vào A") is None
