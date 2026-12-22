"""Xem màn hình on-demand: nhận diện lệnh, chụp 1 ảnh trong RAM, dựng prompt.

Không có vòng chụp liên tục, không lưu ảnh xuống đĩa, không đọc bộ nhớ game.
"""

from vat.vision.capture import (
    BlackFrameError,
    CaptureDependencyError,
    CaptureError,
    CaptureUnavailable,
    RawFrame,
    ScreenFrame,
    capture_screen_jpeg,
    encode_screen_frame,
)
from vat.vision.intent import (
    KIND_DESCRIBE,
    KIND_READ_CHAT,
    KIND_TRANSLATE,
    ScreenIntent,
    detect_screen_intent,
)
from vat.vision.limiter import VisionLimiter
from vat.vision.prompt import build_vision_messages
from vat.vision.replies import (
    VISION_BLACK_FRAME_REPLY,
    VISION_COOLDOWN_REPLY,
    VISION_DISABLED_REPLY,
    VISION_ERROR_REPLY,
    VISION_LIMIT_REPLY,
    VISION_UNCLEAR_REPLY,
)

__all__ = [
    "BlackFrameError",
    "CaptureDependencyError",
    "CaptureError",
    "CaptureUnavailable",
    "KIND_DESCRIBE",
    "KIND_READ_CHAT",
    "KIND_TRANSLATE",
    "RawFrame",
    "ScreenFrame",
    "ScreenIntent",
    "VISION_BLACK_FRAME_REPLY",
    "VISION_COOLDOWN_REPLY",
    "VISION_DISABLED_REPLY",
    "VISION_ERROR_REPLY",
    "VISION_LIMIT_REPLY",
    "VISION_UNCLEAR_REPLY",
    "VisionLimiter",
    "build_vision_messages",
    "capture_screen_jpeg",
    "detect_screen_intent",
    "encode_screen_frame",
]
