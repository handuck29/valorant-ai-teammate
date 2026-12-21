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
