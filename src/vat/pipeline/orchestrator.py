"""Nối một lượt: gate → dedupe → session → LLM → câu trả lời."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from typing import Callable

from vat.pipeline.brain import TurnContext, build_messages, parse_reply
from vat.pipeline.gate import Gate
from vat.pipeline.identity_guard import is_identity_question
from vat.pipeline.session import Decision, Dedupe, Session, should_interrupt
from vat.providers.base import Provider
from vat.types import Transcript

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
    ) -> None:
        self.gate = gate
        self.session = session
        self.provider = provider
        self.persona = persona
        self.ai_name = ai_name
        self.context_provider = context_provider
        self.clock = clock
        self.dedupe = dedupe or Dedupe()

    def handle(self, transcript: Transcript) -> TurnResult:
        heard = transcript.text
        now = self.clock()

        if not heard.strip():
            return TurnResult(None, "empty", heard)

        gate_result = self.gate.check(heard)
        if not gate_result.triggered:
            return TurnResult(None, "gate_drop", heard, "none")

        if self.dedupe.is_duplicate(heard, transcript.source, now):
            return TurnResult(None, "duplicate", heard, gate_result.reason)

        decision = self.session.decide(now)
        if decision is not Decision.SPEAK:
            return TurnResult(None, decision.value, heard, gate_result.reason)

        ctx = replace(
            self.context_provider(),
            heard=heard,
            is_identity_question=is_identity_question(heard),
        )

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

    def interrupt_if_needed(self, *, ai_speaking: bool, voice_active_s: float) -> bool:
        return should_interrupt(ai_speaking=ai_speaking, voice_active_s=voice_active_s)
