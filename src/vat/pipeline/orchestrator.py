"""Nối một lượt: gate → dedupe → session → (vision/relay) → LLM → câu trả lời."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable

from vat.config import AppConfig
from vat.control.intent import detect_control_intent
from vat.pipeline.brain import (
    TurnContext,
    build_messages,
    build_relay_messages,
    parse_reply,
    parse_relay_reply,
)
from vat.pipeline.gate import Gate
from vat.pipeline.identity_guard import is_identity_question
from vat.pipeline.relay import RELAY_EMPTY_REPLY, RelayCommand, detect_relay_command
from vat.pipeline.session import Decision, Dedupe, Session, should_interrupt
from vat.providers.base import Provider
from vat.types import Transcript
from vat.vision.capture import BlackFrameError, CaptureError
from vat.vision.intent import ScreenIntent, detect_screen_intent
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

if TYPE_CHECKING:
    from vat.control.service import ControlService

log = logging.getLogger(__name__)


@dataclass
class TurnResult:
    say: str | None
    decision: str
    heard: str
    reason: str = ""
    draw: tuple = ()


class Orchestrator:
    def __init__(
        self,
        gate: Gate,
        session: Session,
        provider: Provider,
        *,
        persona: str,
        ai_name: str,
        context_provider: Callable[[], TurnContext],
        clock: Callable[[], float] = time.monotonic,
        dedupe: Dedupe | None = None,
        config_provider: Callable[[], AppConfig] | None = None,
        capture: Callable[..., object] | None = None,
        vision_limiter: VisionLimiter | None = None,
        control: "ControlService | None" = None,
    ) -> None:
        self.gate = gate
        self.session = session
        self.provider = provider
        self.persona = persona
        self.ai_name = ai_name
        self.context_provider = context_provider
        self.clock = clock
        self.dedupe = dedupe or Dedupe()
        if config_provider is None:
            fallback = AppConfig()
            config_provider = lambda: fallback  # noqa: E731 - tiny default provider
        self.config_provider = config_provider
        self._capture = capture
        self.vision_limiter = vision_limiter or VisionLimiter()
        self.control = control

    def _clear_usage(self) -> None:
        """A canned reply must not be billed with the previous turn's tokens."""
        if hasattr(self.provider, "last_usage"):
            try:
                self.provider.last_usage = {}
            except Exception:  # noqa: BLE001 - usage is advisory only
                pass

    def handle(self, transcript: Transcript) -> TurnResult:
        heard = transcript.text
        now = self.clock()
        self._clear_usage()

        if not heard.strip():
            return TurnResult(None, "empty", heard)

        gate_result = self.gate.check(heard)
        if not gate_result.triggered:
            return TurnResult(None, "gate_drop", heard, "none")

        if self.dedupe.is_duplicate(heard, transcript.source, now):
            return TurnResult(None, "duplicate", heard, gate_result.reason)

        # Emergency stop always works: even when muted/in cooldown, and without
        # waiting for the LLM. It only tightens safety (releases input, turns the
        # machine-control permission off).
        if self.control is not None:
            intent = detect_control_intent(heard)
            if intent is not None and intent.kind == "stop":
                reply = self.control.handle_voice(heard, gate=self.gate)
                if reply is not None:
                    return TurnResult(reply.say or None, "control", heard, "stop")

        decision = self.session.decide(now)
        if decision is not Decision.SPEAK:
            return TurnResult(None, decision.value, heard, gate_result.reason)

        ctx = replace(
            self.context_provider(),
            heard=heard,
            is_identity_question=is_identity_question(heard),
        )

        # An explicit "nói với đội ..." is unambiguous, even when the content
        # mentions the screen ("nói với đội địch đang ở trên màn hình").
        relay = detect_relay_command(heard)
        if relay is not None:
            return self._handle_relay(relay, ctx, heard, now)

        if self.control is not None:
            control_reply = self.control.handle_voice(heard, gate=self.gate)
            if control_reply is not None:
                if control_reply.say:
                    self.session.note_spoken(now)
                    return TurnResult(control_reply.say, "control", heard, "control")
                self.session.note_spoken(now)
                return TurnResult(None, "control", heard, "started")

        screen = detect_screen_intent(heard)
        if screen is not None:
            return self._handle_vision(screen, ctx, heard, now)

        try:
            raw = self.provider.chat(build_messages(ctx, self.persona, self.ai_name))
        except Exception as exc:  # noqa: BLE001 - surface as a decision, never crash
            log.warning("LLM lỗi: %s", exc)
            return TurnResult(None, "error", heard, str(exc))

        reply = parse_reply(
            raw, ai_name=self.ai_name, is_identity_question=ctx.is_identity_question
        )
        if not reply.should_speak:
            # A draw-only reply still counts as an answer: the screen changed.
            if reply.draw:
                self.session.note_spoken(now)
                return TurnResult(None, "draw", heard, reply.reason, reply.draw)
            return TurnResult(None, "suppressed", heard, reply.reason)

        self.session.note_spoken(now)
        return TurnResult(reply.say, "speak", heard, reply.reason, reply.draw)

    def _handle_vision(
        self, intent: ScreenIntent, ctx: TurnContext, heard: str, now: float
    ) -> TurnResult:
        cfg = self.config_provider().vision
        if not cfg.enabled:
            self.session.note_spoken(now)
            return TurnResult(
                VISION_DISABLED_REPLY, "vision_disabled", heard, "vision_off"
            )

        epoch = int(getattr(self.session, "match_epoch", 0) or 0)
        blocked = self.vision_limiter.check(
            now,
            epoch,
            cooldown_s=cfg.cooldown_s,
            max_per_match=cfg.max_per_match,
        )
        if blocked == "cooldown":
            self.session.note_spoken(now)
            return TurnResult(
                VISION_COOLDOWN_REPLY, "vision_cooldown", heard, "cooldown"
            )
        if blocked == "limit":
            self.session.note_spoken(now)
            return TurnResult(VISION_LIMIT_REPLY, "vision_limit", heard, "limit")

        try:
            if self._capture is not None:
                frame = self._capture(
                    max_width=cfg.max_width, quality=cfg.jpeg_quality
                )
            else:
                from vat.vision.capture import capture_screen_jpeg

                frame = capture_screen_jpeg(
                    max_width=cfg.max_width, quality=cfg.jpeg_quality
                )
        except BlackFrameError as exc:
            self.session.note_spoken(now)
            return TurnResult(
                VISION_BLACK_FRAME_REPLY, "vision_error", heard, str(exc)
            )
        except CaptureError as exc:
            self.session.note_spoken(now)
            return TurnResult(VISION_ERROR_REPLY, "vision_error", heard, str(exc))
        except Exception as exc:  # noqa: BLE001 - capture must never kill the loop
            self.session.note_spoken(now)
            return TurnResult(VISION_ERROR_REPLY, "vision_error", heard, str(exc))

        # The frame is counted even if the API fails, so a broken model cannot
        # be hammered once per utterance.
        self.vision_limiter.note(now, epoch)

        messages = build_vision_messages(
            ctx, self.persona, self.ai_name, kind=intent.kind, heard=heard
        )
        try:
            raw = self.provider.chat_image(
                messages,
                frame.jpeg,
                model=cfg.model,
                detail=cfg.detail,
            )
        except Exception as exc:  # noqa: BLE001 - report, never crash
            log.warning("Vision LLM lỗi: %s", exc)
            self.session.note_spoken(now)
            return TurnResult(VISION_ERROR_REPLY, "vision_error", heard, str(exc))

        reply = parse_reply(
            raw, ai_name=self.ai_name, is_identity_question=ctx.is_identity_question
        )
        if not reply.say:
            self.session.note_spoken(now)
            return TurnResult(
                VISION_UNCLEAR_REPLY,
                "vision_error",
                heard,
                reply.reason or "empty_reply",
            )
        if not reply.should_speak:
            return TurnResult(None, "suppressed", heard, reply.reason)

        self.session.note_spoken(now)
        reason = f"{intent.kind}:{reply.reason}" if reply.reason else intent.kind
        return TurnResult(reply.say, "vision", heard, reason)

    def _handle_relay(
        self, relay: RelayCommand, ctx: TurnContext, heard: str, now: float
    ) -> TurnResult:
        if not relay.has_content:
            self.session.note_spoken(now)
            return TurnResult(RELAY_EMPTY_REPLY, "relay_empty", heard, "empty")

        messages = build_relay_messages(
            ctx, self.persona, self.ai_name, heard=heard
        )
        try:
            raw = self.provider.chat(messages)
        except Exception as exc:  # noqa: BLE001 - surface as a decision
            log.warning("LLM lỗi (relay): %s", exc)
            return TurnResult(None, "error", heard, str(exc))

        reply = parse_relay_reply(
            raw, ai_name=self.ai_name, is_identity_question=ctx.is_identity_question
        )
        if not reply.should_speak or not reply.say:
            return TurnResult(None, "suppressed", heard, reply.reason or "empty")

        self.session.note_spoken(now)
        reason = f"relay:{reply.reason}" if reply.reason else "relay"
        return TurnResult(reply.say, "speak", heard, reason)

    def interrupt_if_needed(self, *, ai_speaking: bool, voice_active_s: float) -> bool:
        return should_interrupt(ai_speaking=ai_speaking, voice_active_s=voice_active_s)
