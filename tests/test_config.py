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


def test_v030_defaults_are_safe_off(tmp_path: Path):
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.audio.monitor_cable is True
    assert cfg.ptt.enabled is False
    assert cfg.ptt.key == "V"
    assert cfg.ptt.max_hold_s == 20.0
    assert cfg.ptt.tail_ms == 150
    assert cfg.vision.enabled is False
    assert cfg.vision.model == ""
    assert cfg.vision.detail == "auto"
    assert cfg.vision.max_width == 1280
    assert cfg.vision.jpeg_quality == 80
    assert cfg.vision.cooldown_s == 5.0
    assert cfg.vision.max_per_match == 20


def test_v030_roundtrip(tmp_path: Path):
    cfg = load_config(tmp_path / "missing.toml")
    cfg.audio.monitor_cable = False
    cfg.ptt.enabled = True
    cfg.ptt.key = "b"
    cfg.ptt.max_hold_s = 12.5
    cfg.ptt.tail_ms = 250
    cfg.vision.enabled = True
    cfg.vision.model = "gpt-4.1-mini"
    cfg.vision.detail = "low"
    cfg.vision.max_width = 1600
    cfg.vision.jpeg_quality = 65
    cfg.vision.cooldown_s = 8.0
    cfg.vision.max_per_match = 10
    again = load_config(save_config(cfg, tmp_path / "config.toml"))
    assert again.audio.monitor_cable is False
    assert again.ptt.enabled is True
    assert again.ptt.key == "B"
    assert again.ptt.max_hold_s == 12.5
    assert again.ptt.tail_ms == 250
    assert again.vision.enabled is True
    assert again.vision.model == "gpt-4.1-mini"
    assert again.vision.detail == "low"
    assert again.vision.max_width == 1600
    assert again.vision.jpeg_quality == 65
    assert again.vision.cooldown_s == 8.0
    assert again.vision.max_per_match == 10


def test_new_sections_in_toml_are_loaded_and_clamped(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[audio]
output_mode = "CABLE"
monitor_cable = "không phải bool"

[ptt]
enabled = true
key = "f13"
max_hold_s = 999
tail_ms = -5

[vision]
enabled = true
model = "  vision-x  "
detail = "HIGH"
max_width = 10
jpeg_quality = 500
cooldown_s = -1
max_per_match = 9999
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.audio.output_mode == "cable"
    assert cfg.audio.monitor_cable is True  # invalid flag → safe default
    assert cfg.ptt.enabled is True and cfg.ptt.key == "F13"
    assert cfg.ptt.max_hold_s == 60.0 and cfg.ptt.tail_ms == 0
    assert cfg.vision.enabled is True and cfg.vision.model == "vision-x"
    assert cfg.vision.detail == "high"
    assert cfg.vision.max_width == 320 and cfg.vision.jpeg_quality == 95
    assert cfg.vision.cooldown_s == 0.0 and cfg.vision.max_per_match == 500


def test_invalid_ptt_key_and_vision_detail_fall_back(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[ptt]
key = "không hợp lệ"

[vision]
detail = "ultra"
enabled = "có"
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.ptt.key == "V"
    assert cfg.vision.detail == "auto"
    assert cfg.vision.enabled is False


def test_non_numeric_new_fields_use_defaults(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[ptt]
max_hold_s = "mười"
tail_ms = "x"

[vision]
max_width = ""
jpeg_quality = "cao"
cooldown_s = "lâu"
max_per_match = "nhiều"
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.ptt.max_hold_s == 20.0 and cfg.ptt.tail_ms == 150
    assert cfg.vision.max_width == 1280 and cfg.vision.jpeg_quality == 80
    assert cfg.vision.cooldown_s == 5.0 and cfg.vision.max_per_match == 20


def test_normalize_config_sanitizes_direct_mutations():
    from vat.config import AppConfig, normalize_config

    cfg = AppConfig()
    cfg.audio.output_mode = "loa"
    cfg.audio.monitor_cable = None
    cfg.ptt.enabled = 1  # not a bool
    cfg.ptt.key = "vv"
    cfg.ptt.max_hold_s = float("nan")
    cfg.vision.detail = "LOW"
    cfg.vision.max_width = True  # bool must not count as 1
    cfg.vision.jpeg_quality = 30
    normalize_config(cfg)
    assert cfg.audio.output_mode == "auto" and cfg.audio.monitor_cable is True
    assert cfg.ptt.enabled is False and cfg.ptt.key == "V"
    assert cfg.ptt.max_hold_s == 20.0
    assert cfg.vision.detail == "low" and cfg.vision.max_width == 1280
    assert cfg.vision.jpeg_quality == 30


def test_example_config_file_loads(monkeypatch):
    from vat.config import AppConfig

    monkeypatch.delenv("VAT_API_KEY", raising=False)
    example = Path(__file__).resolve().parent.parent / "config.example.toml"
    cfg = load_config(example)
    defaults = AppConfig()
    assert cfg.api.base_url == defaults.api.base_url
    assert cfg.api.chat_model == defaults.api.chat_model
    assert cfg.audio.output_mode == defaults.audio.output_mode
    assert cfg.audio.monitor_cable == defaults.audio.monitor_cable
    assert cfg.ptt == defaults.ptt
    assert cfg.vision == defaults.vision
    assert cfg.draw == defaults.draw
    assert cfg.control == defaults.control
    assert cfg.memory == defaults.memory
    assert cfg.watchdog == defaults.watchdog


def test_v040_control_defaults_and_no_enabled_flag(tmp_path: Path):
    cfg = load_config(tmp_path / "missing.toml")
    c = cfg.control
    assert c.session_minutes == 15.0
    assert c.max_steps == 8
    assert c.step_delay_ms == 100
    assert c.screen_feedback is True
    assert c.settle_ms == 250
    assert c.allow_files is True
    assert c.allow_voice is True
    assert c.block_in_valorant is True
    assert c.agent_url == "http://127.0.0.1:8790"
    assert c.agent_token_file == "agent_token.txt"
    assert not hasattr(c, "enabled")


def test_v040_control_roundtrip_writes_no_enabled(tmp_path: Path):
    import tomllib

    cfg = load_config(tmp_path / "missing.toml")
    cfg.control.session_minutes = 30.0
    cfg.control.max_steps = 9
    cfg.control.step_delay_ms = 100
    cfg.control.screen_feedback = False
    cfg.control.settle_ms = 750
    cfg.control.allow_files = False
    cfg.control.allow_voice = False
    cfg.control.block_in_valorant = False
    cfg.control.agent_url = "http://192.168.1.20:8790"
    cfg.control.agent_token_file = "secret_token.txt"
    path = save_config(cfg, tmp_path / "config.toml")
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    assert "enabled" not in raw["control"]

    again = load_config(path)
    assert again.control.session_minutes == 30.0
    assert again.control.max_steps == 9
    assert again.control.step_delay_ms == 100
    assert again.control.screen_feedback is False
    assert again.control.settle_ms == 750
    assert again.control.allow_files is False
    assert again.control.allow_voice is False
    assert again.control.block_in_valorant is False
    assert again.control.agent_url == "http://192.168.1.20:8790"
    assert again.control.agent_token_file == "secret_token.txt"
    assert not hasattr(again.control, "enabled")


def test_v040_control_toml_loaded_and_clamped(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[control]
enabled = true
session_minutes = 999
max_steps = 99
step_delay_ms = -20
screen_feedback = 0
settle_ms = 99999
allow_files = "khong"
allow_voice = "khong"
block_in_valorant = 0
agent_url = "file:///C:/Windows"
agent_token_file = "  tok.txt  "
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.control.session_minutes == 120.0
    assert cfg.control.max_steps == 15
    assert cfg.control.step_delay_ms == 0
    assert cfg.control.screen_feedback is True  # giá trị lạ → mặc định an toàn
    assert cfg.control.settle_ms == 3000
    assert cfg.control.allow_files is True
    assert cfg.control.allow_voice is True  # giá trị lạ → mặc định an toàn
    assert cfg.control.block_in_valorant is True
    assert cfg.control.agent_url == ""
    assert cfg.control.agent_token_file == "tok.txt"
    # Cờ enabled trong file bị bỏ qua hoàn toàn.
    assert not hasattr(cfg.control, "enabled")
    assert cfg.control.session_minutes != 0


def test_v040_control_toml_lower_bounds_and_bad_numbers(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[control]
session_minutes = -5
max_steps = 0
step_delay_ms = 99999
agent_url = "javascript:alert(1)"
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.control.session_minutes == 1.0
    assert cfg.control.max_steps == 1
    assert cfg.control.step_delay_ms == 2000
    assert cfg.control.agent_url == ""

    path.write_text(
        """
[control]
session_minutes = "lâu"
max_steps = "nhiều"
step_delay_ms = "chậm"
settle_ms = "mãi"
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.control.session_minutes == 15.0
    assert cfg.control.max_steps == 8
    assert cfg.control.step_delay_ms == 100
    assert cfg.control.settle_ms == 250
    assert cfg.control.screen_feedback is True
    assert cfg.control.allow_files is True


def test_v060_memory_defaults_off_and_clamped(tmp_path: Path):
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.memory.enabled is False
    assert cfg.memory.max_notes == 40

    path = tmp_path / "config.toml"
    path.write_text(
        """
[memory]
enabled = "có"
max_notes = 999
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.memory.enabled is False  # giá trị lạ → mặc định an toàn
    assert cfg.memory.max_notes == 100

    path.write_text("[memory]\nenabled = true\nmax_notes = 1\n", encoding="utf-8")
    cfg = load_config(path)
    assert cfg.memory.enabled is True and cfg.memory.max_notes == 5


def test_v060_memory_roundtrip(tmp_path: Path):
    cfg = load_config(tmp_path / "missing.toml")
    cfg.memory.enabled = True
    cfg.memory.max_notes = 60
    again = load_config(save_config(cfg, tmp_path / "config.toml"))
    assert again.memory.enabled is True and again.memory.max_notes == 60
