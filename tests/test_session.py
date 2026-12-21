from vat.config import GateConfig
from vat.pipeline.session import CostMeter, Decision, Dedupe, Session, estimate_cost, should_interrupt


def test_cooldown():
    s = Session(GateConfig())
    assert s.decide(0.0) is Decision.SPEAK
    s.note_spoken(0.0)
    assert s.decide(1.0) is Decision.DROP_COOLDOWN
    assert s.decide(3.0) is Decision.SPEAK


def test_budget():
    s = Session(GateConfig(max_per_10min=2))
    s.note_spoken(0.0)
    s.note_spoken(10.0)
    assert s.decide(20.0) is Decision.DROP_BUDGET
    s.begin_round()
    assert s.decide(20.0) is Decision.SPEAK


def test_budget_window_slides():
    s = Session(GateConfig(max_per_10min=1))
    s.note_spoken(0.0)
    assert s.decide(601.0) is Decision.SPEAK


def test_mute_wins():
    s = Session(GateConfig())
    s.set_muted(True)
    assert s.decide(0.0) is Decision.DROP_MUTED


def test_begin_match_resets_last():
    s = Session(GateConfig())
    s.note_spoken(0.0)
    s.begin_match()
    assert s.decide(0.1) is Decision.SPEAK


def test_barge_in():
    assert should_interrupt(ai_speaking=True, voice_active_s=0.35)
    assert not should_interrupt(ai_speaking=False, voice_active_s=0.9)
    assert not should_interrupt(ai_speaking=True, voice_active_s=0.1)


def test_dedupe_same_text_other_source():
    d = Dedupe(window_s=2.0)
    assert not d.is_duplicate("ê may ơi", "mic", 0.0)
    assert d.is_duplicate("Ê May ơi!", "loopback", 1.0)
    assert not d.is_duplicate("ê may ơi", "mic", 5.0)


def test_dedupe_same_source_not_duplicate():
    d = Dedupe(window_s=2.0)
    assert not d.is_duplicate("ê may ơi", "mic", 0.0)
    assert not d.is_duplicate("ê may ơi", "mic", 1.0)


def test_cost_meter_budget():
    assert estimate_cost({"prompt_tokens": 1000, "completion_tokens": 100}, 2.0, 8.0) > 0
    m = CostMeter(budget_usd=0.01)
    m.add(0.004)
    assert not m.over_budget()
    m.add(0.02)
    assert m.over_budget() and m.exceeded


def test_cost_meter_has_exceeded_logged_flag():
    """The audio loop warns once; the flag must exist on the meter itself."""
    m = CostMeter(budget_usd=0.01)
    assert m.exceeded_logged is False
    m.add(0.02)
    m.exceeded_logged = True
    assert m.exceeded_logged is True


def test_cost_meter_set_budget_clears_logged_when_raised():
    """Raising the budget from the dashboard must let May speak again."""
    m = CostMeter(budget_usd=0.01)
    m.add(0.02)
    m.exceeded_logged = True
    m.set_budget(0.10)
    assert m.budget_usd == 0.10
    assert not m.over_budget()
    assert m.exceeded_logged is False
    # Lowering below spend re-arms the warning.
    m.set_budget(0.005)
    assert m.over_budget() and m.exceeded_logged is False
