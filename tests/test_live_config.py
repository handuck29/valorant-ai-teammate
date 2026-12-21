"""Dashboard edits must reach the running pipeline without a restart."""

import vat.__main__ as main_mod
from vat.config import load_config
from vat.pipeline.brain import TurnContext
from vat.pipeline.gate import Gate
from vat.pipeline.orchestrator import Orchestrator
from vat.pipeline.session import Session
from vat.providers.fake import FakeProvider
from vat.ui.server import AppState


def _state(tmp_path):
    cfg = load_config(tmp_path / "c.toml")
    return AppState(
        config=cfg, session=Session(cfg.gate), gate=Gate(cfg.may),
        config_path=tmp_path / "c.toml",
    )


class _Provider:
    def __init__(self):
        self.base_url = "https://old.example/v1"
        self.api_key = ""
        self.chat_model = "old-chat"
        self.stt_model = "old-stt"
        self.tts_model = "old-tts"


class _TTS:
    def __init__(self):
        self.voice = "vi-VN-HoaiMyNeural"


def _orchestrator():
    cfg = load_config()
    return Orchestrator(
        gate=Gate(cfg.may), session=Session(cfg.gate),
        provider=FakeProvider(reply="ok"), persona="p", ai_name="May",
        context_provider=lambda: TurnContext(),
    )


def test_api_key_entered_in_dashboard_reaches_provider(tmp_path):
    """The main flow is: start app, type key in dashboard, Save. It must work."""
    state = _state(tmp_path)
    provider = _Provider()
    orch = _orchestrator()

    state.config.api.api_key = "sk-new"
    state.config.api.base_url = "https://api.groq.com/openai/v1"
    state.config.api.chat_model = "llama-3.1"
    state.config.api.stt_model = "whisper-large-v3"
    state.config.api.tts_model = "playai-tts"

    main_mod._apply_live_config(state, _TTS(), orch, provider=provider)

    assert provider.api_key == "sk-new"
    assert "groq.com" in provider.base_url
    assert provider.chat_model == "llama-3.1"
    assert provider.stt_model == "whisper-large-v3"
    assert provider.tts_model == "playai-tts"


def test_live_config_without_provider_still_syncs_voice_and_name(tmp_path):
    state = _state(tmp_path)
    tts = _TTS()
    orch = _orchestrator()

    state.config.api.tts_voice = "vi-VN-NamMinhNeural"
    state.config.may.name = "linh"
    main_mod._apply_live_config(state, tts, orch)

    assert tts.voice == "vi-VN-NamMinhNeural"
    assert orch.ai_name == "Linh"


def test_live_config_updates_gate_context(tmp_path):
    state = _state(tmp_path)
    state.config.may.agent = "Reyna"
    state.config.may.nickname = "Bin"
    state.config.may.teammates = ["An", "Bình"]
    main_mod._apply_live_config(state, _TTS(), _orchestrator())

    assert state.gate.may.agent == "Reyna"
    assert state.gate.may.nickname == "Bin"
    assert state.gate.may.teammates == ["An", "Bình"]


def test_offline_mode_uses_dashboard_state(tmp_path, monkeypatch, capsys):
    """Offline mode shows a dashboard; mute and forced-say must work there too."""
    import builtins
    import threading

    state = _state(tmp_path)
    state.config.api.api_key = ""  # no network calls
    state.session.set_muted(True)

    lines = iter(["ê may vào A đi", "exit"])
    monkeypatch.setattr(builtins, "input", lambda *a, **k: next(lines))

    main_mod.run_offline(state.config, threading.Event(), state=state)
    out = capsys.readouterr().out
    # Muted session must block the reply, proving the dashboard's Session is used.
    assert "May:" not in out
    assert "muted" in out


def test_offline_mode_reports_forced_say(tmp_path, monkeypatch, capsys):
    import builtins
    import threading

    from vat.pipeline.orchestrator import Orchestrator
    from vat.providers.fake import FakeProvider

    state = _state(tmp_path)
    state.provider_factory = None

    captured = {}

    def fake_handle(transcript):
        captured["text"] = transcript.text
        from vat.pipeline.orchestrator import TurnResult
        return TurnResult("ok đội", "speak", transcript.text)

    orch = Orchestrator(
        gate=state.gate, session=state.session, provider=FakeProvider(reply="ok"),
        persona="p", ai_name="May", context_provider=lambda: TurnContext(),
    )
    monkeypatch.setattr(orch, "handle", fake_handle)

    lines = iter(["ê may xin chào", "exit"])
    monkeypatch.setattr(builtins, "input", lambda *a, **k: next(lines))

    main_mod.run_offline(state.config, threading.Event(), state=state, orchestrator=orch)
    out = capsys.readouterr().out
    assert "May: ok đội" in out
    assert captured["text"] == "ê may xin chào"


def test_budget_limit_stops_may(tmp_path, monkeypatch, capsys):
    """README promises 'đặt hạn mức trong config để tự dừng' — it must actually stop."""
    import builtins
    import threading

    from vat.pipeline.orchestrator import Orchestrator
    from vat.providers.fake import FakeProvider

    state = _state(tmp_path)
    state.config.api.budget_usd = 0.01  # config is the source of truth
    state.cost.set_budget(0.01)
    state.cost.add(0.02)  # already over budget

    orch = Orchestrator(
        gate=state.gate, session=state.session, provider=FakeProvider(reply="ok"),
        persona="p", ai_name="May", context_provider=lambda: TurnContext(),
    )
    lines = iter(["ê may vào A đi", "exit"])
    monkeypatch.setattr(builtins, "input", lambda *a, **k: next(lines))

    main_mod.run_offline(state.config, threading.Event(), state=state, orchestrator=orch)
    out = capsys.readouterr().out
    assert "May:" not in out
    assert "hạn mức" in out.lower()


def test_live_config_syncs_budget_so_raising_it_resumes_speech(tmp_path):
    """The budget error says 'tăng budget_usd để nói tiếp' — via dashboard too."""
    state = _state(tmp_path)
    state.cost.budget_usd = 0.01
    state.cost.add(0.02)
    state.cost.exceeded_logged = True
    assert state.cost.over_budget()

    state.config.api.budget_usd = 0.50
    main_mod._apply_live_config(state, _TTS(), _orchestrator())

    assert state.cost.budget_usd == 0.50
    assert not state.cost.over_budget()
    assert state.cost.exceeded_logged is False


def test_offline_mode_resumes_when_budget_raised_in_dashboard(tmp_path, monkeypatch, capsys):
    """The stop message says 'tăng budget_usd để nói tiếp' — dashboard edit must resume."""
    import builtins
    import threading

    from vat.pipeline.orchestrator import Orchestrator
    from vat.providers.fake import FakeProvider

    state = _state(tmp_path)
    state.config.api.budget_usd = 0.01
    state.cost.set_budget(0.01)
    state.cost.add(0.02)

    orch = Orchestrator(
        gate=state.gate, session=state.session, provider=FakeProvider(reply="ok"),
        persona="p", ai_name="May", context_provider=lambda: TurnContext(),
    )

    prompts = {"n": 0}

    def fake_input(*a, **k):
        prompts["n"] += 1
        if prompts["n"] == 1:
            return "ê may vào A đi"          # blocked: over budget
        if prompts["n"] == 2:
            state.config.api.budget_usd = 1.0    # user raises limit on dashboard
            return "ê may vào A đi"
        return "exit"

    monkeypatch.setattr(builtins, "input", fake_input)
    main_mod.run_offline(state.config, threading.Event(), state=state, orchestrator=orch)
    out = capsys.readouterr().out
    assert "vượt hạn mức" in out
    assert out.count("May: ok") == 1
