"""Kiểm thử lõi điều khiển máy: quyền, danh sách trắng, planner, service."""

from __future__ import annotations

import json
import sys
import threading
import time

import pytest

from vat.config import AppConfig, MayConfig
from vat.control.actions import (
    PlanError,
    canonical_app,
    validate_action,
    validate_actions,
)
from vat.control.desktop import (
    DesktopError,
    UnsupportedDesktopBackend,
    create_backend,
    key_vk,
)
from vat.control.intent import detect_control_intent
from vat.control.permission import (
    ControlDisabled,
    ControlPermission,
    MAX_TTL_S,
    MIN_TTL_S,
)
from vat.control.planner import DEFAULT_SAY, DENIED_SAY, EMPTY_SAY, parse_plan, plan_command
from vat.control.service import (
    AgentPermissionClient,
    ControlService,
    ControlUnavailable,
)
from vat.pipeline.gate import Gate
from vat.providers.fake import FakeProvider


# ---------------------------------------------------------------------------
# Permission
# ---------------------------------------------------------------------------
def test_permission_starts_off_and_expires():
    now = [100.0]
    perm = ControlPermission(clock=lambda: now[0], default_ttl_s=120.0)
    snap = perm.snapshot()
    assert snap.enabled is False and snap.remaining_s == 0.0
    with pytest.raises(ControlDisabled):
        perm.require()

    snap = perm.set(True, reason="test", ttl_s=120.0)
    assert snap.enabled is True and snap.remaining_s == 120.0
    assert perm.require().enabled is True

    now[0] += 60.0
    assert abs(perm.snapshot().remaining_s - 60.0) < 1e-6

    now[0] += 61.0
    expired = perm.snapshot()
    assert expired.enabled is False
    assert expired.remaining_s == 0.0
    assert "Hết thời hạn" in expired.reason
    with pytest.raises(ControlDisabled):
        perm.require()


def test_permission_clamps_ttl_and_handles_bad_values():
    perm = ControlPermission(clock=lambda: 0.0, default_ttl_s=300.0)
    assert perm.set(True, ttl_s=1.0).remaining_s == MIN_TTL_S
    assert perm.set(True, ttl_s=10**9).remaining_s == MAX_TTL_S
    assert perm.set(True, ttl_s=float("nan")).remaining_s == 300.0
    assert perm.set(True, ttl_s=None).remaining_s == 300.0

    off = perm.set(False, reason="tắt")
    assert off.enabled is False and off.reason == "tắt"
    # Tắt xong bật lại không bị dính thời hạn cũ.
    assert perm.set(True, ttl_s=60.0).enabled is True


def test_control_config_has_no_enabled_flag():
    cfg = AppConfig()
    assert not hasattr(cfg.control, "enabled")
    assert cfg.control.session_minutes == 15.0
    assert cfg.control.max_steps == 8
    assert cfg.control.screen_feedback is True
    assert cfg.control.settle_ms == 250
    assert cfg.control.allow_files is True
    assert cfg.control.allow_voice is True
    assert cfg.control.block_in_valorant is True


# ---------------------------------------------------------------------------
# Actions allow-list
# ---------------------------------------------------------------------------
def test_app_names_are_normalized_and_allowlisted():
    assert canonical_app("notepad") == "notepad"
    assert canonical_app("Notepad.exe") == "notepad"
    assert canonical_app("ứng dụng notepad") == "notepad"
    assert canonical_app("Máy Tính") == "calculator"
    assert canonical_app("máy tính") == "calculator"
    assert canonical_app("  quản lý file ") == "explorer"
    assert canonical_app("cài đặt") == "settings"
    assert canonical_app("cmd.exe") is None
    assert canonical_app("powershell") is None
    assert canonical_app("") is None


def test_validate_valid_actions():
    assert validate_action({"type": "open_app", "app": "Máy Tính"}) == {
        "type": "open_app",
        "app": "calculator",
    }
    assert validate_action({"type": "open_url", "url": "https://example.com/a?b=1"}) == {
        "type": "open_url",
        "url": "https://example.com/a?b=1",
    }
    assert validate_action({"type": "type_text", "text": "xin chào"}) == {
        "type": "type_text",
        "text": "xin chào",
    }
    assert validate_action({"type": "press_keys", "keys": "Ctrl + Shift + Esc"}) == {
        "type": "press_keys",
        "keys": "ctrl+shift+esc",
    }
    assert validate_action({"type": "press_keys", "keys": "F5"})["keys"] == "f5"
    assert validate_action({"type": "click", "x": 10, "y": 20}) == {
        "type": "click",
        "x": 10,
        "y": 20,
        "button": "left",
        "clicks": 1,
    }
    assert validate_action(
        {"type": "click", "x": 10, "y": 20, "button": "right", "clicks": 2}
    )["clicks"] == 2
    assert validate_action({"type": "move", "x": 0, "y": 65535})["type"] == "move"
    assert validate_action({"type": "scroll", "amount": -20})["amount"] == -20
    assert validate_action({"type": "wait", "seconds": 99})["seconds"] == 5.0
    assert validate_action({"type": "wait", "seconds": -3})["seconds"] == 0.05
    assert validate_action(
        {"type": "drag", "x1": 10, "y1": 20, "x2": 300, "y2": 200, "duration": 0.5}
    ) == {
        "type": "drag",
        "x1": 10,
        "y1": 20,
        "x2": 300,
        "y2": 200,
        "duration": 0.5,
    }
    # Kéo quá lâu/quá ngắn bị kẹp trong 0.05..2.0.
    assert validate_action(
        {"type": "drag", "x1": 0, "y1": 0, "x2": 1, "y2": 1, "duration": 99}
    )["duration"] == 2.0
    assert validate_action(
        {"type": "drag", "x1": 0, "y1": 0, "x2": 1, "y2": 1, "duration": 0.001}
    )["duration"] == 0.05
    # App mở rộng (v0.5.0).
    assert canonical_app("Firefox") == "firefox"
    assert canonical_app("winword.exe") == "word"
    assert canonical_app("PowerPoint") == "powerpoint"
    assert canonical_app("VS Code") == "vscode"
    assert canonical_app("telegram desktop") == "telegram"
    assert canonical_app("zalo") == "zalo"
    assert canonical_app("cốc cốc") == "coccoc"
    assert canonical_app("terminal") is None
    assert canonical_app("regedit") is None
    # Thao tác file văn bản trong workspace.
    assert validate_action(
        {"type": "write_file", "path": "note.txt", "content": "xin chào"}
    ) == {"type": "write_file", "path": "note.txt", "content": "xin chào"}
    assert validate_action({"type": "read_file", "path": "sub/note.md"}) == {
        "type": "read_file",
        "path": "sub/note.md",
    }
    assert validate_action({"type": "list_files", "path": ""}) == {
        "type": "list_files",
        "path": "",
    }


@pytest.mark.parametrize(
    "action",
    [
        {"type": "run_shell", "cmd": "del *"},
        {"type": "write_file", "path": "../escape.txt", "content": "x"},
        {"type": "write_file", "path": "C:\\Windows\\x.txt", "content": "x"},
        {"type": "write_file", "path": "script.exe", "content": "x"},
        {"type": "write_file", "path": "a.txt", "content": "x" * 4001},
        {"type": "read_file", "path": "secret.env"},
        {"type": "read_file", "path": "/etc/passwd.txt"},
        {"type": "append_file", "path": "con.txt", "content": "x"},
        {"type": "open_app", "app": "powershell"},
        {"type": "open_app", "app": "cmd.exe"},
        {"type": "open_app", "app": "regedit"},
        {"type": "open_app", "app": "terminal"},
        {"type": "open_url", "url": "file:///etc/passwd"},
        {"type": "open_url", "url": "javascript:alert(1)"},
        {"type": "open_url", "url": "ftp://example.com"},
        {"type": "open_url", "url": "https://exa mple.com"},
        {"type": "type_text", "text": ""},
        {"type": "type_text", "text": "x" * 501},
        {"type": "type_text", "text": "a\x00b"},
        {"type": "press_keys", "keys": "ctrl"},
        {"type": "press_keys", "keys": "ctrl+khongco"},
        {"type": "press_keys", "keys": "ctrl+a+b+c+d"},
        {"type": "press_keys", "keys": "win+r"},
        {"type": "press_keys", "keys": "r+win"},
        {"type": "press_keys", "keys": "win+x"},
        {"type": "press_keys", "keys": "win+s"},
        {"type": "press_keys", "keys": "win+q"},
        {"type": "press_keys", "keys": "ctrl+esc"},
        {"type": "press_keys", "keys": "esc+ctrl"},
        {"type": "press_keys", "keys": "ctrl+ctrl+s"},
        {"type": "click", "x": -1, "y": 0},
        {"type": "click", "x": 10, "y": 70000},
        {"type": "click", "x": 10, "y": 10, "clicks": 3},
        {"type": "click", "x": 10, "y": 10, "button": "side"},
        {"type": "click", "x": 1.5, "y": 10},
        {"type": "click", "x": True, "y": 10},
        {"type": "drag", "x1": 0, "y1": 0, "x2": 10},
        {"type": "drag", "x1": 0, "y1": 0, "x2": -5, "y2": 10},
        {"type": "drag", "x1": 0, "y1": 0, "x2": 5, "y2": 5, "duration": "lâu"},
        {"type": "move", "x": 10},
        {"type": "scroll", "amount": 0},
        {"type": "scroll", "amount": 21},
        {"type": "wait", "seconds": "lâu"},
        "not-an-object",
    ],
)
def test_validate_rejects_unsafe_or_bad_actions(action):
    with pytest.raises(PlanError):
        validate_action(action)


def test_validate_actions_limits_and_all_or_nothing():
    ok = validate_actions([{"type": "open_app", "app": "notepad"}] * 3, max_steps=3)
    assert len(ok) == 3
    with pytest.raises(PlanError):
        validate_actions([{"type": "open_app", "app": "notepad"}] * 3, max_steps=2)
    with pytest.raises(PlanError):
        validate_actions([{"type": "open_app", "app": "notepad"}] * 16, max_steps=15)
    assert (
        len(
            validate_actions(
                [{"type": "open_app", "app": "notepad"}] * 15, max_steps=15
            )
        )
        == 15
    )
    assert validate_actions(None) == []
    # allow_files=False chặn mọi thao tác file.
    with pytest.raises(PlanError):
        validate_action(
            {"type": "read_file", "path": "a.txt"}, allow_files=False
        )
    with pytest.raises(PlanError):
        validate_actions(
            [{"type": "list_files", "path": ""}], allow_files=False
        )
    # Một hành động xấu làm hỏng cả kế hoạch.
    with pytest.raises(PlanError):
        validate_actions(
            [
                {"type": "open_app", "app": "notepad"},
                {"type": "run_shell", "cmd": "whoami"},
            ]
        )


# ---------------------------------------------------------------------------
# Desktop fallback
# ---------------------------------------------------------------------------
def test_unsupported_backend_is_safe():
    backend = UnsupportedDesktopBackend("chỉ Windows")
    assert backend.available() == (False, "chỉ Windows")
    for call in (
        lambda: backend.open_app("notepad"),
        lambda: backend.open_url("https://example.com"),
        lambda: backend.type_text("x"),
        lambda: backend.press_keys("enter"),
        lambda: backend.click(0, 0),
        lambda: backend.move(0, 0),
        lambda: backend.scroll(1),
        lambda: backend.drag(0, 0, 10, 10),
    ):
        with pytest.raises(DesktopError):
            call()


def test_key_vk_table():
    assert key_vk("enter") == 0x0D
    assert key_vk("Ctrl") == 0x11
    assert key_vk("f12") == 0x7B
    with pytest.raises(DesktopError):
        key_vk("khong-co")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows dùng backend thật")
def test_create_backend_non_windows_is_unavailable():
    backend = create_backend()
    ok, why = backend.available()
    assert ok is False and "Windows" in why


# ---------------------------------------------------------------------------
# Planner
# ---------------------------------------------------------------------------
def test_parse_plan_from_fenced_json():
    raw = (
        "```json\n"
        + json.dumps(
            {
                "say": "Mở notepad rồi gõ xin chào nhé.",
                "actions": [
                    {"type": "open_app", "app": "notepad"},
                    {"type": "wait", "seconds": 0.2},
                    {"type": "type_text", "text": "xin chào"},
                ],
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    plan = parse_plan(raw, max_steps=6)
    assert plan.error == ""
    assert [a["type"] for a in plan.actions] == ["open_app", "wait", "type_text"]
    assert plan.say == "Mở notepad rồi gõ xin chào nhé."


def test_parse_plan_rejects_whole_plan_on_unsafe_action():
    raw = json.dumps(
        {
            "say": "Chạy lệnh nhé",
            "actions": [
                {"type": "open_app", "app": "notepad"},
                {"type": "run_shell", "cmd": "dir"},
            ],
        }
    )
    plan = parse_plan(raw)
    assert plan.actions == []
    assert plan.say == DENIED_SAY
    assert plan.error


def test_parse_plan_handles_invalid_json_and_empty_plan():
    bad = parse_plan("không phải json")
    assert bad.actions == [] and bad.say == DEFAULT_SAY and bad.error

    empty = parse_plan(json.dumps({"say": "", "actions": []}))
    assert empty.actions == [] and empty.say == EMPTY_SAY


def test_parse_plan_caps_say_to_15_words():
    words = " ".join(f"từ{i}" for i in range(30))
    plan = parse_plan(
        json.dumps(
            {
                "say": words,
                "actions": [{"type": "open_app", "app": "notepad"}],
            }
        )
    )
    assert len(plan.say.split()) == 15


def test_plan_command_uses_provider_and_contains_safety_prompt():
    provider = FakeProvider(
        reply=json.dumps(
            {
                "say": "Đã mở notepad.",
                "actions": [{"type": "open_app", "app": "notepad"}],
            }
        )
    )
    plan = plan_command(provider, "mở notepad", persona="Bạn là May.", max_steps=3)
    assert plan.actions == [{"type": "open_app", "app": "notepad"}]
    messages = provider.last_messages
    assert messages[1] == {"role": "user", "content": "mở notepad"}
    system = messages[0]["content"]
    assert "không có shell" in system.lower() or "Không có shell" in system
    assert "0..3" in system


def test_plan_command_surfaces_provider_errors():
    class Boom(FakeProvider):
        def chat(self, messages):
            raise RuntimeError("api down")

    plan = plan_command(Boom(), "mở notepad")
    assert "api down" in plan.error
    assert plan.actions == []
    assert plan.say == DEFAULT_SAY


# ---------------------------------------------------------------------------
# Intent detection (voice)
# ---------------------------------------------------------------------------
def test_intent_detects_open_commands():
    assert detect_control_intent("May ơi mở notepad") == detect_control_intent(
        "may oi mo notepad"
    )
    intent = detect_control_intent("May ơi mở notepad")
    assert intent.kind == "command" and intent.matched == "open_app"
    assert intent.app == "notepad"

    assert detect_control_intent("mở máy tính").app == "may tinh"
    assert detect_control_intent("mở ứng dụng notepad").app == "notepad"
    assert detect_control_intent("mở trang web google.com").matched == "open_url"
    assert detect_control_intent("mở https://example.com").matched == "open_url"


def test_intent_detects_typing_and_mouse_commands():
    assert detect_control_intent("May ơi gõ xin chào").kind == "command"
    assert detect_control_intent("bấm phím ctrl s").matched == "bam phim"
    assert detect_control_intent("click vào nút").matched == "click"
    assert detect_control_intent("cuộn xuống").matched == "cuon"


def test_intent_detects_stop_and_enable():
    assert detect_control_intent("May ơi dừng điều khiển").kind == "stop"
    assert detect_control_intent("May ơi tắt quyền điều khiển máy").kind == "stop"
    assert detect_control_intent("May ơi stop now").kind == "stop"
    assert detect_control_intent("May dừng khẩn cấp").kind == "stop"
    assert detect_control_intent("May ơi bật quyền điều khiển").kind == "enable"
    assert detect_control_intent("May ơi cho phép điều khiển").kind == "enable"


def test_intent_ignores_in_game_chatter():
    for text in (
        "ê may vào A đi",
        "mở A đi",
        "bấm V đi",
        "cuối trận rồi",
        "sắp thắng rồi",
        "đội ơi rotate B",
    ):
        assert detect_control_intent(text) is None, text


# ---------------------------------------------------------------------------
# ControlService
# ---------------------------------------------------------------------------
class FakeDesktop:
    name = "fake"

    def __init__(self, *, available: bool = True, foreground: str = "") -> None:
        self._available = available
        self.foreground = foreground
        self.actions: list[tuple] = []
        self.released = 0
        self.before_action = None  # optional hook(action)
        self._lock = threading.Lock()

    def available(self) -> tuple[bool, str]:
        return (True, "") if self._available else (False, "backend giả không khả dụng")

    def screen_size(self) -> tuple[int, int]:
        return 1920, 1080

    def foreground_process(self) -> str:
        return self.foreground

    def _record(self, kind: str, *args) -> str:
        with self._lock:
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


def _plan(*actions, say="Xong rồi nhé."):
    return json.dumps({"say": say, "actions": list(actions)}, ensure_ascii=False)


def _config(**control) -> AppConfig:
    cfg = AppConfig()
    cfg.control.step_delay_ms = 0
    cfg.control.screen_feedback = False  # mặc định test dùng kế hoạch chữ
    for key, value in control.items():
        setattr(cfg.control, key, value)
    return cfg


def _service(
    tmp_path,
    *,
    cfg: AppConfig | None = None,
    reply: str | None = None,
    provider=None,
    backend=None,
    permission=None,
    gate=None,
    clock=None,
):
    cfg = cfg or _config()
    backend = backend or FakeDesktop()
    provider = provider or FakeProvider(reply=reply or _plan({"type": "open_app", "app": "notepad"}))
    events: list[tuple[str, str, str]] = []
    says: list[str] = []
    syncs: list[tuple[bool, float | None]] = []
    kwargs = {}
    if clock is not None:
        kwargs["clock"] = clock
    svc = ControlService(
        permission=permission or ControlPermission(),
        config_provider=lambda: cfg,
        provider_getter=lambda: provider,
        backend=backend,
        on_event=lambda kind, text, note: events.append((kind, text, note)),
        on_say=says.append,
        audit_path=tmp_path / "control.jsonl",
        agent_sync=lambda enabled, ttl: (syncs.append((enabled, ttl)) or "ok"),
        agent_sync_async=False,
        **kwargs,
    )
    return svc, backend, provider, events, says, syncs, cfg


def _wait_idle(svc: ControlService, timeout: float = 3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = svc.status()
        if not st["busy"]:
            return st
        time.sleep(0.005)
    raise AssertionError("job không kết thúc kịp")


def test_service_default_off_blocks_commands(tmp_path):
    svc, backend, _provider, _events, _says, _syncs, _cfg = _service(tmp_path)
    result = svc.handle_command("mở notepad")
    assert result.accepted is False and result.reason == "disabled"
    assert backend.actions == []
    assert svc.status()["enabled"] is False
    assert not (tmp_path / "control.jsonl").exists()


def test_service_enable_uses_config_ttl_syncs_agent_and_audits(tmp_path):
    cfg = _config(session_minutes=7.0)
    cfg.api.api_key = "sk-secret-key"
    svc, _backend, _provider, _events, _says, syncs, _cfg = _service(tmp_path, cfg=cfg)

    snap = svc.set_permission(True)
    assert 419.0 <= snap.remaining_s <= 420.0
    assert syncs == [(True, snap.remaining_s)]
    status = svc.status()
    assert status["enabled"] is True
    assert status["available"] is True
    assert status["backend"] == "fake"
    assert "sk-secret-key" not in json.dumps(status)

    audit = (tmp_path / "control.jsonl").read_text(encoding="utf-8")
    assert "permission_on" in audit and "sk-secret-key" not in audit

    svc.set_permission(False)
    assert syncs[-1] == (False, None)
    assert svc.status()["enabled"] is False
    assert "permission_off" in (tmp_path / "control.jsonl").read_text(encoding="utf-8")


def test_service_unavailable_backend_cannot_be_enabled(tmp_path):
    backend = FakeDesktop(available=False)
    svc, _backend, _provider, _events, _says, syncs, _cfg = _service(
        tmp_path, backend=backend
    )
    with pytest.raises(ControlUnavailable):
        svc.set_permission(True)
    assert svc.status()["enabled"] is False
    assert svc.status()["available"] is False
    assert syncs == []
    assert svc.handle_command("mở notepad").reason == "disabled"


def test_service_runs_steps_in_order_and_reports_result(tmp_path):
    reply = _plan(
        {"type": "open_app", "app": "notepad"},
        {"type": "type_text", "text": "Xin chào"},
        {"type": "press_keys", "keys": "ctrl+s"},
        say="Đã mở notepad và gõ xin chào.",
    )
    svc, backend, _provider, events, says, _syncs, _cfg = _service(tmp_path, reply=reply)
    svc.set_permission(True)
    result = svc.handle_command("mở notepad gõ xin chào")
    assert result.accepted is True and result.reason == "started"

    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "done"
    assert job["say"] == "Đã mở notepad và gõ xin chào."
    assert [s["ok"] for s in job["steps"]] == [True, True, True]
    assert backend.actions == [
        ("open_app", "notepad"),
        ("type_text", "Xin chào"),
        ("press_keys", "ctrl+s"),
    ]
    assert ("may", "Đã mở notepad và gõ xin chào.", "control") in events
    assert says == []  # lệnh từ dashboard không đọc to

    audit = [
        json.loads(line)
        for line in (tmp_path / "control.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    command = [r for r in audit if r["event"] == "command"][-1]
    assert command["status"] == "done" and len(command["steps"]) == 3
    assert command["source"] == "dashboard"


def test_service_rejects_unsafe_plan_without_touching_backend(tmp_path):
    reply = json.dumps(
        {
            "say": "Chạy shell nhé",
            "actions": [
                {"type": "open_app", "app": "notepad"},
                {"type": "run_shell", "cmd": "del /f *"},
            ],
        }
    )
    svc, backend, _provider, events, _says, _syncs, _cfg = _service(tmp_path, reply=reply)
    svc.set_permission(True)
    assert svc.handle_command("chạy shell xoá file").accepted is True
    st = _wait_idle(svc)
    assert st["job"]["status"] == "error"
    assert st["job"]["say"] == DENIED_SAY
    assert "run_shell" in st["job"]["error"]
    assert backend.actions == []
    assert any(kind == "error" for kind, _t, _n in events)


def test_service_invalid_json_plan_is_error(tmp_path):
    svc, backend, _provider, _events, _says, _syncs, _cfg = _service(tmp_path, reply="hmm")
    svc.set_permission(True)
    svc.handle_command("mở notepad")
    st = _wait_idle(svc)
    assert st["job"]["status"] == "error"
    assert st["job"]["say"] == DEFAULT_SAY
    assert backend.actions == []


def test_service_requires_permission_before_every_step(tmp_path):
    started = threading.Event()
    proceed = threading.Event()
    backend = FakeDesktop()

    def hook(_action):
        started.set()
        proceed.wait(2.0)

    backend.before_action = hook
    reply = _plan(
        {"type": "open_app", "app": "notepad"},
        {"type": "type_text", "text": "không được gõ"},
    )
    svc, backend, _provider, _events, _says, syncs, _cfg = _service(
        tmp_path, backend=backend, reply=reply
    )
    svc.set_permission(True)
    svc.handle_command("mở notepad")
    assert started.wait(2.0)
    svc.set_permission(False)
    proceed.set()
    st = _wait_idle(svc)
    assert st["job"]["status"] == "stopped"
    assert backend.actions == [("open_app", "notepad")]
    assert syncs[-1] == (False, None)
    assert backend.released >= 1


def test_service_expiry_mid_job_cancels_without_running_next_step(tmp_path):
    now = [1000.0]
    started = threading.Event()
    proceed = threading.Event()
    backend = FakeDesktop()

    def hook(_action):
        started.set()
        proceed.wait(2.0)

    backend.before_action = hook
    permission = ControlPermission(clock=lambda: now[0])
    reply = _plan(
        {"type": "open_app", "app": "notepad"},
        {"type": "type_text", "text": "không được gõ"},
    )
    svc, backend, _provider, _events, _says, syncs, _cfg = _service(
        tmp_path, backend=backend, permission=permission, reply=reply
    )
    svc.set_permission(True, ttl_s=30.0)
    svc.handle_command("mở notepad")
    assert started.wait(2.0)
    now[0] += 31.0
    proceed.set()
    st = _wait_idle(svc)
    assert st["enabled"] is False
    assert st["job"]["status"] == "stopped"
    assert backend.actions == [("open_app", "notepad")]
    assert (False, None) in syncs
    audit = (tmp_path / "control.jsonl").read_text(encoding="utf-8")
    assert "permission_expired" in audit


def test_service_stop_cancels_pending_wait(tmp_path):
    reply = _plan(
        {"type": "wait", "seconds": 5},
        {"type": "open_app", "app": "notepad"},
    )
    svc, backend, _provider, events, _says, _syncs, _cfg = _service(tmp_path, reply=reply)
    svc.set_permission(True)
    svc.handle_command("chờ rồi mở notepad")
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        st = svc.status()
        if st["job"] and st["job"]["steps"]:
            break
        time.sleep(0.005)
    svc.stop("test dừng khẩn cấp")
    st = _wait_idle(svc)
    assert st["enabled"] is False
    assert st["job"]["status"] == "stopped"
    assert backend.actions == []
    assert backend.released >= 1
    assert any(text == "Đã dừng khẩn cấp và tắt quyền điều khiển máy." for _k, text, _n in events)


def test_service_blocks_input_when_valorant_foreground(tmp_path):
    valorant = r"C:\Riot Games\VALORANT\live\ShooterGame\Binaries\Win64\VALORANT-Win64-Shipping.exe"
    backend = FakeDesktop(foreground=valorant)
    reply = _plan({"type": "type_text", "text": "xin chào"})
    svc, backend, _provider, _events, _says, _syncs, _cfg = _service(
        tmp_path, backend=backend, reply=reply
    )
    svc.set_permission(True)
    svc.handle_command("gõ xin chào")
    st = _wait_idle(svc)
    assert st["job"]["status"] == "error"
    assert "VALORANT" in st["job"]["error"]
    assert backend.actions == []
    assert st["job"]["steps"][0]["ok"] is False

    # Mở app không gửi input vào game nên vẫn được phép.
    provider2 = FakeProvider(reply=_plan({"type": "open_app", "app": "calculator"}))
    svc._provider_getter = lambda: provider2
    svc.handle_command("mở máy tính")
    st = _wait_idle(svc)
    assert st["job"]["status"] == "done"
    assert backend.actions == [("open_app", "calculator")]

    # Tắt chặn thì gõ chữ chạy lại bình thường.
    backend.foreground = ""
    provider3 = FakeProvider(reply=reply)
    svc._provider_getter = lambda: provider3
    svc.handle_command("gõ xin chào")
    st = _wait_idle(svc)
    assert st["job"]["status"] == "done"
    assert ("type_text", "xin chào") in backend.actions


def test_service_block_in_valorant_can_be_disabled(tmp_path):
    backend = FakeDesktop(foreground="VALORANT-Win64-Shipping.exe")
    cfg = _config(block_in_valorant=False)
    reply = _plan({"type": "type_text", "text": "ok"})
    svc, backend, _provider, _events, _says, _syncs, _cfg = _service(
        tmp_path, cfg=cfg, backend=backend, reply=reply
    )
    svc.set_permission(True)
    svc.handle_command("gõ ok")
    st = _wait_idle(svc)
    assert st["job"]["status"] == "done"
    assert backend.actions == [("type_text", "ok")]


def test_service_busy_dedupe_and_re_enable_keeps_stop_event(tmp_path):
    now = [500.0]
    started = threading.Event()
    proceed = threading.Event()
    backend = FakeDesktop()

    def hook(action):
        if action[0] == "open_app" and action[1] == "notepad":
            started.set()
            proceed.wait(2.0)

    backend.before_action = hook
    reply = _plan({"type": "open_app", "app": "notepad"})
    svc, backend, _provider, _events, _says, _syncs, _cfg = _service(
        tmp_path, backend=backend, reply=reply, clock=lambda: now[0]
    )
    svc.permission = ControlPermission(clock=lambda: now[0])
    svc.set_permission(True)
    assert svc.handle_command("mở notepad").accepted is True
    assert started.wait(2.0)

    busy = svc.handle_command("mở máy tính")
    assert busy.accepted is False and busy.reason == "busy"

    # Bật lại quyền khi đang chạy không được làm mất stop event của job.
    svc.set_permission(True)
    proceed.set()
    st = _wait_idle(svc)
    assert st["job"]["status"] == "done"
    assert backend.actions == [("open_app", "notepad")]

    backend.before_action = None
    now[0] += 0.1
    assert svc.handle_command("Mở Notepad!").accepted is True
    assert _wait_idle(svc)["job"]["status"] == "done"

    now[0] += 0.5
    dup = svc.handle_command("Mở Notepad!")
    assert dup.accepted is False and dup.reason == "duplicate"

    now[0] += 2.5
    again = svc.handle_command("Mở Notepad!")
    assert again.accepted is True
    st = _wait_idle(svc)
    assert st["job"]["status"] == "done"


def test_service_step_count_uses_configured_max_steps(tmp_path):
    reply = _plan(*[{"type": "open_app", "app": "notepad"}] * 4)
    cfg = _config(max_steps=2)
    svc, backend, _provider, _events, _says, _syncs, _cfg = _service(
        tmp_path, cfg=cfg, reply=reply
    )
    svc.set_permission(True)
    svc.handle_command("mở notepad nhiều lần")
    st = _wait_idle(svc)
    assert st["job"]["status"] == "error"
    assert backend.actions == []
    assert "2" in st["job"]["error"]


def test_service_voice_flow(tmp_path):
    cfg = _config(allow_voice=True)
    reply = _plan({"type": "open_app", "app": "notepad"}, say="Đã mở notepad cho bạn.")
    svc, backend, _provider, events, says, _syncs, _cfg = _service(
        tmp_path, cfg=cfg, reply=reply
    )
    gate = Gate(MayConfig())

    # Không gọi tên May → nhường cho chat thường.
    assert svc.handle_voice("mở notepad", gate=gate) is None

    # Quyền tắt → nhắc mở dashboard.
    reply_off = svc.handle_voice("May ơi mở notepad", gate=gate)
    assert reply_off is not None and "tắt" in reply_off.say.lower()

    # Bật quyền bằng giọng nói bị từ chối.
    enable = svc.handle_voice("May ơi bật quyền điều khiển", gate=gate)
    assert enable is not None and "dashboard" in enable.say.lower()
    assert svc.status()["enabled"] is False

    svc.set_permission(True)

    # Tắt lệnh thoại trong config → từ chối.
    cfg.control.allow_voice = False
    denied = svc.handle_voice("May ơi mở notepad", gate=gate)
    assert denied is not None and "tắt lệnh" in denied.say.lower()

    # Bật lệnh thoại → chạy nền, trả lời ngay rỗng, kết quả đọc qua on_say.
    cfg.control.allow_voice = True
    started = svc.handle_voice("May ơi mở notepad", gate=gate)
    assert started is not None and started.say == ""
    st = _wait_idle(svc)
    assert st["job"]["status"] == "done" and st["job"]["source"] == "voice"
    assert backend.actions == [("open_app", "notepad")]
    assert says == ["Đã mở notepad cho bạn."]
    assert ("may", "Đã mở notepad cho bạn.", "control") in events

    # Dừng bằng giọng nói luôn được phép.
    stop = svc.handle_voice("May ơi dừng điều khiển", gate=gate)
    assert stop is not None and "dừng" in stop.say.lower()
    assert svc.status()["enabled"] is False


def test_service_voice_stop_generic_phrase_ignored_when_off(tmp_path):
    svc, _backend, _provider, _events, _says, _syncs, _cfg = _service(tmp_path)
    gate = Gate(MayConfig())
    assert svc.handle_voice("May dừng lại ngay", gate=gate) is None
    assert svc.handle_voice("May ơi dừng điều khiển", gate=gate) is not None


def test_service_shutdown_releases_and_turns_off(tmp_path):
    svc, backend, _provider, _events, _says, syncs, _cfg = _service(tmp_path)
    svc.set_permission(True)
    svc.shutdown()
    assert svc.status()["enabled"] is False
    assert backend.released >= 1
    assert syncs[-1] == (False, None)


def test_service_backend_failure_stops_job(tmp_path):
    class FailingDesktop(FakeDesktop):
        def type_text(self, text: str) -> str:
            raise DesktopError("không gõ được")

    backend = FailingDesktop()
    reply = _plan(
        {"type": "open_app", "app": "notepad"},
        {"type": "type_text", "text": "x"},
        {"type": "open_app", "app": "calculator"},
    )
    svc, backend, _provider, _events, _says, _syncs, _cfg = _service(
        tmp_path, backend=backend, reply=reply
    )
    svc.set_permission(True)
    svc.handle_command("mở notepad")
    st = _wait_idle(svc)
    assert st["job"]["status"] == "error"
    assert "không gõ được" in st["job"]["say"] or "không gõ được" in st["job"]["error"]
    assert backend.actions == [("open_app", "notepad")]
    assert [s["ok"] for s in st["job"]["steps"]] == [True, False]


# ---------------------------------------------------------------------------
# Agent permission sync
# ---------------------------------------------------------------------------
def test_agent_permission_client_reads_token_and_posts(tmp_path, monkeypatch):
    (tmp_path / "agent_token.txt").write_text("tok-abc\n", encoding="utf-8")
    cfg = AppConfig()
    cfg.control.agent_url = "http://127.0.0.1:8790/"
    cfg.control.agent_token_file = "agent_token.txt"

    calls = []

    class Resp:
        status_code = 200

        def json(self):
            return {"ok": True}

    def fake_post(url, *, json, headers, timeout):
        calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return Resp()

    monkeypatch.setattr("vat.control.service.httpx.post", fake_post)
    client = AgentPermissionClient(lambda: cfg, app_dir=lambda: tmp_path, timeout_s=0.25)

    assert client.sync(True, 90.0) == "ok"
    assert calls[-1]["url"] == "http://127.0.0.1:8790/api/permission"
    assert calls[-1]["json"] == {"enabled": True, "ttl_s": 90.0}
    assert calls[-1]["headers"] == {"x-agent-token": "tok-abc"}
    assert calls[-1]["timeout"] == 0.25

    assert client.sync(False) == "ok"
    assert calls[-1]["json"] == {"enabled": False}


def test_agent_permission_client_edge_cases(tmp_path, monkeypatch):
    cfg = AppConfig()
    cfg.control.agent_url = ""
    client = AgentPermissionClient(lambda: cfg, app_dir=lambda: tmp_path)
    assert client.sync(True) == "off"

    cfg.control.agent_url = "http://127.0.0.1:8790"
    cfg.control.agent_token_file = "missing.txt"
    assert client.sync(True) == "no_token"

    (tmp_path / "tok.txt").write_text("secret-token  # comment\n", encoding="utf-8")
    cfg.control.agent_token_file = "tok.txt"

    class Resp:
        status_code = 403

        def json(self):
            return {"ok": False}

    monkeypatch.setattr("vat.control.service.httpx.post", lambda *a, **k: Resp())
    assert client.sync(True) == "http_403"

    def boom(*a, **k):
        raise OSError("down")

    monkeypatch.setattr("vat.control.service.httpx.post", boom)
    assert client.sync(True).startswith("unreachable:")
