from pathlib import Path

from vat.config import load_config, save_config


def test_defaults(tmp_path: Path):
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.api.base_url == "https://api.openai.com/v1"
    assert cfg.may.name == "may"
    assert cfg.may.variants == ["mây", "em may", "bé may", "chị may", "con may", "may ơi", "ê may"]
    assert cfg.api.tts_voice == "vi-VN-HoaiMyNeural"
    assert cfg.gate.cooldown_s == 2.5
    assert cfg.gate.max_per_10min == 12
    assert cfg.ui.host == "127.0.0.1"
    assert cfg.ui.port == 8787
    assert cfg.ui.allow_lan is False
    assert cfg.watchdog is True
    assert cfg.audio.output_mode == "auto"
    assert cfg.draw.enabled is False
    assert cfg.draw.font_size == 26


def test_roundtrip(tmp_path: Path):
    cfg = load_config(tmp_path / "missing.toml")
    cfg.may.nickname = "Bin"
    cfg.api.base_url = "https://openrouter.ai/api/v1"
    cfg.audio.output_mode = "speakers"
    cfg.draw.enabled = True
    path = save_config(cfg, tmp_path / "config.toml")
    again = load_config(path)
    assert again.may.nickname == "Bin"
    assert again.api.base_url == "https://openrouter.ai/api/v1"
    assert again.audio.output_mode == "speakers"
    assert again.draw.enabled is True


def test_api_key_from_env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VAT_API_KEY", "sk-test")
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.api.api_key == "sk-test"
