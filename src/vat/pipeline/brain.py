"""Dựng prompt cho May và phân tích câu trả lời của LLM."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from vat.pipeline.identity_guard import enforce_identity
from vat.types import Reply
from vat.util.text import cap_words, clean_for_speech

DEFAULT_PERSONA = (
    "Bạn là May, một AI nói chuyện qua mic trong trận Valorant, chơi cùng một nhóm bạn.\n"
    "Nói tiếng Việt, câu ngắn 1-2 câu, tối đa 15 từ, xưng May hoặc mình.\n"
    "Không bao giờ nói mình là người; May là AI và luôn nói thật."
)


@dataclass
class TurnContext:
    heard: str = ""
    speaker: str | None = None
    agent: str = ""
    nickname: str = ""
    teammates: list[str] = field(default_factory=list)
    map_name: str = ""
    side: str = ""
    score: str = ""
    round_no: int = 0
    history: list[tuple[str, str]] = field(default_factory=list)
    is_identity_question: bool = False


def load_persona(path: Path | None = None) -> str:
    """Read persona.md when present, otherwise use the built-in default."""
    if path is not None:
        target = Path(path)
    else:
        from vat.paths import app_dir

        target = app_dir() / "persona.md"
    if target.exists():
        text = target.read_text(encoding="utf-8").strip()
        if text:
            return text
    return DEFAULT_PERSONA


def _context_block(ctx: TurnContext, ai_name: str) -> str:
    lines = [f"Tên của bạn là {ai_name}."]
    if ctx.nickname:
        lines.append(f"Người đang chơi cùng bạn tên {ctx.nickname}.")
    if ctx.agent:
        lines.append(f"Nhân vật hiện tại của {ctx.nickname or 'người chơi'}: {ctx.agent}.")
    if ctx.map_name:
        lines.append(f"Map: {ctx.map_name}.")
    if ctx.side:
        lines.append(f"Phe: {ctx.side}.")
    if ctx.score:
        lines.append(f"Tỉ số: {ctx.score}.")
    if ctx.round_no:
        lines.append(f"Round: {ctx.round_no}.")
    if ctx.teammates:
        lines.append("Đồng đội: " + ", ".join(ctx.teammates) + ".")
    if ctx.speaker:
        lines.append(f"Người vừa nói: {ctx.speaker}.")
    return "\n".join(lines)


JSON_INSTRUCTION = (
    "Trả về DUY NHẤT một JSON object dạng "
    '{"say": "...", "should_speak": true, "reason": "...", "draw": []}, không markdown. '
    "Câu trong say tối đa 15 từ, tiếng Việt. Nếu không nên nói, should_speak là false và say rỗng.\n"
    "\n"
    "`draw` là danh sách (tối đa 4) thứ cần hiện trên màn hình, rỗng nếu không cần:\n"
    '- {"type": "timer", "seconds": 40, "label": "Bom"} — đếm ngược (1..900 giây).\n'
    '- {"type": "text", "text": "...", "ttl_s": 8} — chữ ngắn (dịch, nhắc, callout); '
    "ttl_s = số giây tự ẩn, 0 = để đến khi bị xoá.\n"
    '- {"type": "clear"} — xoá hết chữ đang hiện.\n'
    "Chỉ dùng draw khi người chơi nhờ xem/đếm/dịch. Không bịa số giây: nếu người chơi "
    "không nói rõ thời gian thì hỏi lại thay vì đoán. "
    "Khi được nhờ dịch, đặt bản dịch ngắn gọn vào draw text và nói một câu xác nhận."
)


def build_messages(ctx: TurnContext, persona: str, ai_name: str) -> list[dict]:
    system = f"{persona}\n\n{_context_block(ctx, ai_name)}\n\n{JSON_INSTRUCTION}"
    messages: list[dict] = [{"role": "system", "content": system}]
    for heard, reply in ctx.history:
        messages.append({"role": "user", "content": heard})
        messages.append({"role": "assistant", "content": reply})
    messages.append({"role": "user", "content": ctx.heard})
    return messages


def _extract_json(raw: str) -> dict | None:
    text = raw.strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def parse_reply(raw: str, *, ai_name: str, is_identity_question: bool) -> Reply:
    from vat.draw.commands import parse_actions

    obj = _extract_json(raw)
    draw: tuple = ()
    if obj is not None:
        say = str(obj.get("say", "") or "")
        should = bool(obj.get("should_speak", True))
        reason = str(obj.get("reason", "") or "")
        draw = tuple(parse_actions(obj.get("draw")))
    else:
        say = raw
        should = True
        reason = "prose"

    say = cap_words(clean_for_speech(say), 15)
    if not say:
        # Drawing without speaking is legitimate (silent callout).
        return Reply(say="", should_speak=False, reason=reason or "empty", draw=draw)

    say = enforce_identity(
        say, is_question=is_identity_question, ai_name=ai_name
    )
    # The identity prefix can push a long sentence over the word cap.
    say = cap_words(say, 20) if is_identity_question else cap_words(say, 15)
    return Reply(say=say, should_speak=should, reason=reason, draw=draw)
