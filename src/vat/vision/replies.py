"""Câu trả lời cố định cho các lượt xem màn hình (không để LLM tự bịa)."""

from __future__ import annotations

VISION_DISABLED_REPLY = "May chưa bật xem màn hình, bật trong dashboard giúp mình nhé."
VISION_COOLDOWN_REPLY = "Từ từ đã, mình vừa xem màn hình xong."
VISION_LIMIT_REPLY = "Hết lượt xem màn hình trong trận này rồi."
VISION_ERROR_REPLY = "Mình chưa xem được màn hình, kiểm tra lại giúp nhé."
VISION_BLACK_FRAME_REPLY = (
    "Màn hình đang đen, mình không thấy gì. Để Windowed Fullscreen nhé."
)
VISION_UNCLEAR_REPLY = "Mình không thấy rõ gì trên màn hình, thử lại giúp nhé."
