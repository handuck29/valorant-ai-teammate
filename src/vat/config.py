"""Configuration loading, defaults and persistence."""

from __future__ import annotations

import os
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

import tomli_w

MAY_VARIANTS = ["mây", "em may", "bé may", "chị may", "con may", "may ơi", "ê may"]


@dataclass
class ApiConfig:
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    chat_model: str = "gpt-4.1-mini"
    stt_model: str = "whisper-1"
    tts_model: str = "gpt-4o-mini-tts"
    tts_voice: str = "vi-VN-HoaiMyNeural"
    timeout_s: float = 20.0
    price_in_per_1m: float = 0.0
    price_out_per_1m: float = 0.0
    budget_usd: float = 0.0


@dataclass
class MayConfig:
    name: str = "may"
    variants: list[str] = field(default_factory=lambda: list(MAY_VARIANTS))
    agent: str = ""
    nickname: str = ""
    teammates: list[str] = field(default_factory=list)


@dataclass
class AudioConfig:
    loopback_device: str = ""
    mic_device: str = ""
    cable_device: str = ""
    sample_rate: int = 48000
    # "auto"  = dùng VB-Cable nếu có, không có thì nói ra tai nghe (quán net)
    # "cable" = bắt buộc VB-Cable, báo lỗi nếu thiếu
    # "speakers" = luôn nói ra tai nghe/loa, không bao giờ đụng vào mic
    output_mode: str = "auto"


@dataclass
class GateConfig:
    cooldown_s: float = 2.5
    max_per_10min: int = 12
    min_speech_s: float = 0.4
    end_silence_s: float = 0.5
    max_utterance_s: float = 12.0
    vad_aggressiveness: int = 2
    energy_floor: float = 0.005


@dataclass
class UiConfig:
    host: str = "127.0.0.1"
    port: int = 8787
    allow_lan: bool = False
    token: str = ""


@dataclass
class DrawConfig:
    """Overlay chữ/đồng hồ. Mặc định tắt vì Vanguard có thể coi là can thiệp."""

    enabled: bool = False
    font_size: int = 26
    x: int = -1  # -1 = tự canh giữa ngang
    y: int = -1  # -1 = tự đặt gần mép trên


@dataclass
class AppConfig:
    api: ApiConfig = field(default_factory=ApiConfig)
    may: MayConfig = field(default_factory=MayConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    gate: GateConfig = field(default_factory=GateConfig)
    ui: UiConfig = field(default_factory=UiConfig)
    draw: DrawConfig = field(default_factory=DrawConfig)
    watchdog: bool = True


def default_config_path() -> Path:
    from vat.paths import app_dir

    return app_dir() / "config.toml"


def _apply_section(target: Any, values: dict[str, Any]) -> None:
    """Copy known keys from a plain dict onto a dataclass instance."""
    known = {f.name for f in fields(target)}
    for key, value in values.items():
        if key in known:
            setattr(target, key, value)


def load_config(path: Path | None = None) -> AppConfig:
    """Load config from TOML, falling back to defaults for anything missing."""
    cfg = AppConfig()
    target = Path(path) if path is not None else default_config_path()
    if target.exists():
        with target.open("rb") as fh:
            raw = tomllib.load(fh)
        for section in ("api", "may", "audio", "gate", "ui", "draw"):
            values = raw.get(section)
            if isinstance(values, dict):
                _apply_section(getattr(cfg, section), values)
        if isinstance(raw.get("watchdog"), bool):
            cfg.watchdog = raw["watchdog"]

    if not cfg.api.api_key:
        cfg.api.api_key = os.environ.get("VAT_API_KEY", "")
    return cfg


def save_config(cfg: AppConfig, path: Path | None = None) -> Path:
    """Write the whole config back out as TOML."""
    target = Path(path) if path is not None else default_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(cfg)
    target.write_text(tomli_w.dumps(data), encoding="utf-8")
    return target
