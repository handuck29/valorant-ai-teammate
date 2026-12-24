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
    # Ở chế độ cable: phát luôn giọng May ra tai nghe để chính bạn nghe được.
    monitor_cable: bool = True


@dataclass
class PttConfig:
    """Tự giữ phím push-to-talk khi May nói.

    Team Voice Chat của Valorant là PTT-only; gửi phím tự động vào game là vùng
    xám chính sách Riot nên mặc định TẮT, chỉ bật khi người dùng tự chịu rủi ro.
    """

    enabled: bool = False
    key: str = "V"
    max_hold_s: float = 20.0
    tail_ms: int = 150


@dataclass
class VisionConfig:
    """Xem màn hình on-demand: mỗi lần được gọi mới chụp 1 ảnh, không lưu ảnh."""

    enabled: bool = False
    model: str = ""  # rỗng = dùng chat_model
    detail: str = "auto"  # auto | low | high
    max_width: int = 1280
    jpeg_quality: int = 80
    cooldown_s: float = 5.0
    max_per_match: int = 20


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
class ControlConfig:
    """Cấu hình cho phép May điều khiển máy.

    Quyền bật/tắt KHÔNG nằm trong config.toml — nó chỉ sống trong RAM và luôn
    bắt đầu ở trạng thái tắt mỗi lần mở app. Ở đây chỉ là các giới hạn.
    """

    session_minutes: float = 15.0  # tự tắt sau bao nhiêu phút
    max_steps: int = 8  # tối đa thao tác mỗi lệnh
    step_delay_ms: int = 100  # nghỉ giữa các thao tác (chế độ kế hoạch chữ)
    screen_feedback: bool = True  # vòng lặp thị giác: chụp màn hình quan sát sau mỗi thao tác
    settle_ms: int = 250  # chờ giao diện ổn định trước khi chụp lại
    allow_files: bool = True  # cho đọc/ghi file văn bản nhỏ trong workspace
    allow_voice: bool = True  # cho phép lệnh điều khiển bằng giọng nói khi quyền đang bật
    block_in_valorant: bool = True  # không gửi phím/chuột khi VALORANT foreground
    agent_url: str = "http://127.0.0.1:8790"  # PC Agent để đồng bộ quyền (rỗng = tắt)
    agent_token_file: str = "agent_token.txt"


@dataclass
class MemoryConfig:
    """Học hỏi dài hạn: ghi chú cục bộ từ các lần trò chuyện (mặc định TẮT)."""

    enabled: bool = False
    max_notes: int = 40


@dataclass
class AppConfig:
    api: ApiConfig = field(default_factory=ApiConfig)
    may: MayConfig = field(default_factory=MayConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    ptt: PttConfig = field(default_factory=PttConfig)
    vision: VisionConfig = field(default_factory=VisionConfig)
    gate: GateConfig = field(default_factory=GateConfig)
    ui: UiConfig = field(default_factory=UiConfig)
    draw: DrawConfig = field(default_factory=DrawConfig)
    control: ControlConfig = field(default_factory=ControlConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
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


def _flag(value: object, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _int_in(value: object, low: int, high: int, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(high, number))


def _float_in(value: object, low: float, high: float, default: float) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return max(low, min(high, number))


def normalize_hotkey(key: object) -> str | None:
    """Accept A-Z, 0-9 or F1-F24 as a push-to-talk key; None when invalid."""
    text = str(key or "").strip().upper()
    if len(text) == 1 and text.isascii() and text.isalnum():
        return text
    if text.startswith("F") and text[1:].isdigit():
        number = int(text[1:])
        if 1 <= number <= 24:
            return f"F{number}"
    return None


def normalize_config(cfg: AppConfig) -> AppConfig:
    """Clamp values coming from TOML/dashboard so bad input cannot break the app."""
    audio = cfg.audio
    mode = str(audio.output_mode or "auto").strip().lower()
    audio.output_mode = mode if mode in ("auto", "cable", "speakers") else "auto"
    audio.monitor_cable = _flag(audio.monitor_cable, True)

    ptt = cfg.ptt
    ptt.enabled = _flag(ptt.enabled, False)
    ptt.key = normalize_hotkey(ptt.key) or "V"
    ptt.max_hold_s = _float_in(ptt.max_hold_s, 1.0, 60.0, 20.0)
    ptt.tail_ms = _int_in(ptt.tail_ms, 0, 1000, 150)

    vision = cfg.vision
    vision.enabled = _flag(vision.enabled, False)
    vision.model = str(vision.model or "").strip()
    detail = str(vision.detail or "auto").strip().lower()
    vision.detail = detail if detail in ("auto", "low", "high") else "auto"
    vision.max_width = _int_in(vision.max_width, 320, 3840, 1280)
    vision.jpeg_quality = _int_in(vision.jpeg_quality, 30, 95, 80)
    vision.cooldown_s = _float_in(vision.cooldown_s, 0.0, 120.0, 5.0)
    vision.max_per_match = _int_in(vision.max_per_match, 0, 500, 20)

    control = cfg.control
    control.session_minutes = _float_in(control.session_minutes, 1.0, 120.0, 15.0)
    control.max_steps = _int_in(control.max_steps, 1, 15, 8)
    control.step_delay_ms = _int_in(control.step_delay_ms, 0, 2000, 100)
    control.screen_feedback = _flag(control.screen_feedback, True)
    control.settle_ms = _int_in(control.settle_ms, 0, 3000, 250)
    control.allow_files = _flag(control.allow_files, True)
    control.allow_voice = _flag(control.allow_voice, True)
    control.block_in_valorant = _flag(control.block_in_valorant, True)
    url = str(control.agent_url or "").strip()[:200]
    control.agent_url = url if url.startswith(("http://", "https://")) else ""
    control.agent_token_file = str(control.agent_token_file or "").strip()[:200]

    memory = cfg.memory
    memory.enabled = _flag(memory.enabled, False)
    memory.max_notes = _int_in(memory.max_notes, 5, 100, 40)
    return cfg


def load_config(path: Path | None = None) -> AppConfig:
    """Load config from TOML, falling back to defaults for anything missing."""
    cfg = AppConfig()
    target = Path(path) if path is not None else default_config_path()
    if target.exists():
        with target.open("rb") as fh:
            raw = tomllib.load(fh)
        for section in (
            "api",
            "may",
            "audio",
            "ptt",
            "vision",
            "gate",
            "ui",
            "draw",
            "control",
            "memory",
        ):
            values = raw.get(section)
            if isinstance(values, dict):
                _apply_section(getattr(cfg, section), values)
        if isinstance(raw.get("watchdog"), bool):
            cfg.watchdog = raw["watchdog"]

    if not cfg.api.api_key:
        cfg.api.api_key = os.environ.get("VAT_API_KEY", "")
    return normalize_config(cfg)


def save_config(cfg: AppConfig, path: Path | None = None) -> Path:
    """Write the whole config back out as TOML."""
    target = Path(path) if path is not None else default_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(cfg)
    target.write_text(tomli_w.dumps(data), encoding="utf-8")
    return target
