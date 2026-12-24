"""Orchestrator: lệnh điều khiển bằng giọng nói, dừng khẩn cấp, ưu tiên relay."""

from __future__ import annotations

import json
import threading
import time

from vat.config import AppConfig, GateConfig, MayConfig
from vat.control.permission import ControlPermission
from vat.control.service import ControlService
from vat.pipeline.brain import TurnContext
from vat.pipeline.gate import Gate
from vat.pipeline.orchestrator import Orchestrator
from vat.pipeline.session import Session
from vat.providers.fake import FakeProvider
from vat.types import Transcript


class FakeDesktop:
    name = "fake"

    def __init__(self) -> None:
        self.actions: list[tuple] = []
        self.released = 0
        self.before_action = None

    def available(self) -> tuple[bool, str]:
        return True, ""

    def screen_size(self) -> tuple[int, int]:
        return 1920, 1080

    def foreground_process(self) -> str:
        return ""

    def _record(self, kind: str, *args) -> str:
        self.actions.append((kind, *args))
        if self.before_action is not None:
            self.before_action((kind, *args))
        return f"ok:{kind}"

    def open_app(self, app: str) -> str:
        return self._record("open_app", app)

    def open_url(self, url: str) -> str:
        return self._record("open_url", url)

    def type_text(self, text: str) -> str:
        return self._record("type_text", text)

    def press_keys(self, keys: str) -> str:
        return self._record("press_keys", keys)

    def click(self, x: int, y: int, *, button: str = "left", clicks: int = 1) -> str:
        return self._record("click", x, y, button, clicks)

    def move(self, x: int, y: int) -> str:
        return self._record("move", x, y)

    def scroll(self, amount: int) -> str:
        return self._record("scroll", amount)

    def drag(
        self, x1: int, y1: int, x2: int, y2: int, *, duration: float = 0.3
    ) -> str:
        return self._record("drag", x1, y1, x2, y2, duration)

    def release_all(self) -> None:
        self.released += 1


def _ctx():
    return TurnContext(
        heard="",
        speaker=None,
        agent="Jett",
        nickname="Bin",
        teammates=[],
        map_name="Ascent",
        side="tấn công",
        score="0-0",
        round_no=1,
        history=[],
        is_identity_question=False,
    )


def _plan(*actions, say="Đã mở notepad."):
    return json.dumps({"say": say, "actions": list(actions)}, ensure_ascii=False)


def _orch(
    *,
    permission: bool = False,
    allow_voice: bool = True,
    reply: str = "ok vào A",
    plan_reply: str | None = None,
    backend: FakeDesktop | None = None,
    cfg: AppConfig | None = None,
    now: list[float] | None = None,
):
    cfg = cfg or AppConfig()
    cfg.control.step_delay_ms = 0
    cfg.control.screen_feedback = False  # kế hoạch chữ, không chụp màn hình thật
    cfg.control.agent_url = ""
    cfg.control.allow_voice = allow_voice
    backend = backend or FakeDesktop()
    plan_provider = FakeProvider(
        reply=plan_reply
        or _plan({"type": "open_app", "app": "notepad"})
    )
    says: list[str] = []
    svc = ControlService(
        permission=ControlPermission(),
        config_provider=lambda: cfg,
        provider_getter=lambda: plan_provider,
        backend=backend,
        on_say=says.append,
        agent_sync=lambda *_a: "off",
        agent_sync_async=False,
    )
    if permission:
        svc.set_permission(True)
    now = now or [100.0]
    orch = Orchestrator(
        gate=Gate(MayConfig()),
        session=Session(GateConfig()),
        provider=FakeProvider(reply=reply),
        persona="Bạn là May.",
        ai_name="May",
        context_provider=_ctx,
        config_provider=lambda: cfg,
        clock=lambda: now[0],
        control=svc,
    )
    return orch, svc, backend, plan_provider, says, cfg


def _wait_not_busy(svc: ControlService, timeout: float = 3.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = svc.status()
        if not st["busy"]:
            return st
        time.sleep(0.005)
    raise AssertionError("job điều khiển không kết thúc kịp")


def test_normal_game_chatter_still_goes_to_llm():
    orch, _svc, backend, _plan_provider, says, _cfg = _orch(permission=True)
    r = orch.handle(Transcript(text="ê may vào A đi", source="loopback"))
    assert r.decision == "speak" and r.say == "ok vào A"
    assert backend.actions == [] and says == []


def test_unaddressed_control_words_are_ignored():
    orch, _svc, backend, _plan_provider, _says, _cfg = _orch(permission=True)
    r = orch.handle(Transcript(text="mở notepad đi", source="mic"))
    assert r.decision == "gate_drop" and r.say is None
    assert backend.actions == []


def test_voice_control_without_service_unchanged():
    orch = Orchestrator(
        gate=Gate(MayConfig()),
        session=Session(GateConfig()),
        provider=FakeProvider(reply="ok vào A"),
        persona="Bạn là May.",
        ai_name="May",
        context_provider=_ctx,
    )
    assert orch.handle(Transcript(text="May ơi mở notepad", source="mic")).decision == "speak"


def test_voice_command_when_permission_off_reminds_dashboard():
    orch, svc, backend, _plan_provider, _says, _cfg = _orch(permission=False)
    r = orch.handle(Transcript(text="May ơi mở notepad", source="mic"))
    assert r.decision == "control" and r.reason == "control"
    assert r.say and "dashboard" in r.say.lower()
    assert svc.status()["enabled"] is False
    assert backend.actions == []


def test_voice_enable_is_refused():
    orch, svc, backend, _plan_provider, _says, _cfg = _orch(permission=False)
    r = orch.handle(Transcript(text="May ơi bật quyền điều khiển", source="mic"))
    assert r.decision == "control"
    assert r.say and "dashboard" in r.say.lower()
    assert "không tự bật" in r.say.lower()
    assert svc.status()["enabled"] is False and backend.actions == []


def test_voice_command_runs_job_and_speaks_result():
    orch, svc, backend, plan_provider, says, _cfg = _orch(permission=True)
    r = orch.handle(Transcript(text="May ơi mở notepad", source="mic"))
    assert r.decision == "control" and r.reason == "started"
    assert r.say is None  # kết quả sẽ được đọc khi job xong
    st = _wait_not_busy(svc)
    assert st["job"]["status"] == "done" and st["job"]["source"] == "voice"
    assert backend.actions == [("open_app", "notepad")]
    assert says == ["Đã mở notepad."]
    assert plan_provider.calls == ["chat"]


def test_voice_command_blocked_when_allow_voice_off():
    orch, svc, backend, _plan_provider, says, _cfg = _orch(
        permission=True, allow_voice=False
    )
    r = orch.handle(Transcript(text="May ơi mở notepad", source="mic"))
    assert r.decision == "control"
    assert r.say and "tắt lệnh" in r.say.lower()
    assert backend.actions == [] and says == []


def test_voice_stop_works_while_muted():
    orch, svc, backend, _plan_provider, _says, _cfg = _orch(permission=True)
    orch.session.set_muted(True)
    r = orch.handle(Transcript(text="May ơi dừng khẩn cấp", source="mic"))
    assert r.decision == "control" and r.reason == "stop"
    assert r.say and "dừng" in r.say.lower()
    assert svc.status()["enabled"] is False
    assert backend.released >= 1
    assert orch.session.muted is True


def test_voice_stop_works_during_cooldown():
    now = [100.0]
    orch, svc, backend, _plan_provider, _says, _cfg = _orch(permission=True, now=now)
    first = orch.handle(Transcript(text="ê may vào A đi", source="loopback"))
    assert first.decision == "speak"

    # Đang trong cooldown (chưa tăng đồng hồ) nhưng dừng khẩn cấp vẫn chạy.
    r = orch.handle(Transcript(text="May ơi dừng điều khiển", source="mic"))
    assert r.decision == "control" and r.reason == "stop"
    assert svc.status()["enabled"] is False
    assert backend.released >= 1

    # Sau khi dừng, câu nói thường vẫn bị cooldown như cũ.
    normal = orch.handle(Transcript(text="May ơi vào B đi", source="mic"))
    assert normal.decision == "cooldown" and normal.say is None


def test_voice_stop_cancels_running_job():
    started = threading.Event()
    proceed = threading.Event()
    backend = FakeDesktop()
    backend.before_action = lambda _action: (started.set(), proceed.wait(2.0))
    reply = _plan(
        {"type": "open_app", "app": "notepad"},
        {"type": "open_app", "app": "calculator"},
    )
    orch, svc, backend, _plan_provider, _says, _cfg = _orch(
        permission=True, backend=backend, plan_reply=reply
    )
    first = orch.handle(Transcript(text="May ơi mở notepad rồi máy tính", source="mic"))
    assert first.decision == "control" and first.reason == "started"
    assert started.wait(2.0)

    stop = orch.handle(Transcript(text="May ơi dừng khẩn cấp", source="mic"))
    assert stop.decision == "control" and stop.reason == "stop"
    assert svc.status()["enabled"] is False and svc.status()["job"]["status"] == "stopped"
    proceed.set()
    st = _wait_not_busy(svc)
    assert st["job"]["status"] == "stopped"
    assert backend.actions == [("open_app", "notepad")]


def test_ambiguous_stop_phrase_with_permission_off_falls_through_to_chat():
    orch, svc, backend, _plan_provider, _says, _cfg = _orch(permission=False)
    r = orch.handle(Transcript(text="May dừng lại ngay", source="mic"))
    assert r.decision == "speak" and r.say == "ok vào A"
    assert svc.status()["enabled"] is False and backend.actions == []


def test_explicit_stop_phrase_turns_off_even_when_already_off():
    orch, svc, _backend, _plan_provider, _says, _cfg = _orch(permission=False)
    r = orch.handle(Transcript(text="May ơi tắt quyền điều khiển máy", source="mic"))
    assert r.decision == "control" and r.reason == "stop"
    assert svc.status()["enabled"] is False


def test_relay_takes_precedence_over_control_command():
    relay_reply = json.dumps(
        {"say": "Open notepad.", "should_speak": True, "reason": "translated"}
    )
    orch, svc, backend, plan_provider, _says, _cfg = _orch(
        permission=True, reply=relay_reply
    )
    r = orch.handle(Transcript(text="May ơi nói với đội mở notepad", source="mic"))
    assert r.decision == "speak" and r.reason.startswith("relay")
    assert r.say == "Open notepad."
    # Relay dùng LLM thường; dịch vụ điều khiển không được gọi planner.
    assert plan_provider.calls == []
    assert backend.actions == []
    assert svc.status()["job"] is None


def test_voice_stop_duplicate_across_sources_is_dropped():
    orch, svc, _backend, _plan_provider, _says, _cfg = _orch(permission=True)
    first = orch.handle(Transcript(text="May ơi dừng khẩn cấp", source="mic"))
    assert first.decision == "control"
    second = orch.handle(Transcript(text="May ơi dừng khẩn cấp", source="loopback"))
    assert second.decision == "duplicate" and second.say is None
    assert svc.status()["enabled"] is False


def test_teammate_voice_via_loopback_cannot_drive_machine_control():
    orch, svc, backend, plan_provider, says, _cfg = _orch(
        permission=True, reply="Dạ em nghe."
    )
    r = orch.handle(Transcript(text="May ơi mở notepad", source="loopback"))
    assert r.decision == "speak" and r.say == "Dạ em nghe."
    assert backend.actions == [] and plan_provider.calls == [] and says == []
    assert svc.status()["job"] is None
    assert svc.status()["enabled"] is True


def test_player_typed_or_forced_control_still_works():
    orch, svc, backend, _plan_provider, says, _cfg = _orch(permission=True)
    r = orch.handle(Transcript(text="May ơi mở notepad", source="forced"))
    assert r.decision == "control" and r.reason == "started"
    st = _wait_not_busy(svc)
    assert st["job"]["status"] == "done" and st["job"]["source"] == "voice"
    assert backend.actions == [("open_app", "notepad")]
    assert says == ["Đã mở notepad."]


def test_loopback_emergency_stop_still_works():
    orch, svc, backend, _plan_provider, _says, _cfg = _orch(permission=True)
    r = orch.handle(Transcript(text="May ơi dừng khẩn cấp", source="loopback"))
    assert r.decision == "control" and r.reason == "stop"
    assert svc.status()["enabled"] is False and backend.released >= 1
