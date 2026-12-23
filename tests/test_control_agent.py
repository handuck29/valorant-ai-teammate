"""v0.5.0: vòng lặp agent thị giác (xem → làm → xem), fallback và file workspace."""

from __future__ import annotations

import base64
import json
import threading
import time
from pathlib import Path

import pytest

from vat.config import AppConfig
from vat.control.actions import PlanError, validate_action
from vat.control.agent import (
    build_agent_messages,
    parse_agent_step,
    scale_action,
    scale_point,
)
from vat.control.files import (
    MAX_CONTENT_CHARS,
    MAX_READ_RESULT_CHARS,
    WorkspaceError,
    WorkspaceFiles,
)
from vat.control.permission import ControlPermission
from vat.control.planner import (
    DEFAULT_SAY,
    DENIED_SAY,
    DONE_SAY,
    EMPTY_SAY,
    build_control_messages,
    plan_command,
)
from vat.control.service import AGENT_MAX_TOKENS, ControlService
from vat.providers.base import ProviderError
from vat.providers.fake import FakeProvider
from vat.vision.capture import CaptureUnavailable, ScreenFrame

JPEG = b"\xff\xd8\xff\xe0fake-screen-frame\xff\xd9"
JPEG2 = b"\xff\xd8\xff\xe0second-frame\xff\xd9"
VALORANT = (
    r"C:\Riot Games\VALORANT\live\ShooterGame\Binaries\Win64"
    r"\VALORANT-Win64-Shipping.exe"
)


class FakeDesktop:
    name = "fake"

    def __init__(self, *, foreground: str = "") -> None:
        self.foreground = foreground
        self.actions: list[tuple] = []
        self.released = 0
        self.before_action = None
        self._lock = threading.Lock()

    def available(self) -> tuple[bool, str]:
        return True, ""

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


class FakeCapture:
    def __init__(
        self,
        frame: ScreenFrame | None = None,
        error: Exception | None = None,
    ) -> None:
        self.frame = frame or ScreenFrame(
            jpeg=JPEG, width=1280, height=720, backend="fake"
        )
        self.error = error
        self.calls: list[dict] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.frame


def _reply(say: str, action=None, *, done: bool | None = None) -> str:
    obj = {"say": say}
    if done is None:
        done = action is None
    obj["done"] = done
    if action is not None:
        obj["action"] = action
    return json.dumps(obj, ensure_ascii=False)


def _plan(*actions, say="Xong rồi nhé."):
    return json.dumps({"say": say, "actions": list(actions)}, ensure_ascii=False)


def _wait_idle(svc: ControlService, timeout: float = 4.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = svc.status()
        if not st["busy"]:
            return st
        time.sleep(0.005)
    raise AssertionError("job điều khiển không kết thúc kịp")


def _wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("điều kiện không xảy ra kịp")


def _service(
    tmp_path: Path,
    *,
    replies: list[str] | None = None,
    plan_reply: str | None = None,
    provider=None,
    capture: FakeCapture | None = None,
    backend: FakeDesktop | None = None,
    workspace: Path | None = None,
    **control,
) -> tuple[ControlService, FakeDesktop, FakeProvider, FakeCapture, AppConfig]:
    cfg = AppConfig()
    cfg.control.step_delay_ms = 0
    cfg.control.screen_feedback = True
    cfg.control.settle_ms = 0
    cfg.control.max_steps = 8
    cfg.control.allow_files = True
    cfg.control.agent_url = ""
    cfg.vision.max_width = 1024
    cfg.vision.jpeg_quality = 70
    for key, value in control.items():
        setattr(cfg.control, key, value)
    backend = backend or FakeDesktop()
    capture = capture or FakeCapture()
    if provider is None:
        provider = FakeProvider(
            reply=plan_reply
            if plan_reply is not None
            else _plan({"type": "open_app", "app": "calculator"}),
            image_replies=list(replies or []),
        )
    svc = ControlService(
        permission=ControlPermission(),
        config_provider=lambda: cfg,
        provider_getter=lambda: provider,
        backend=backend,
        on_event=lambda *_a: None,
        on_say=lambda *_a: None,
        audit_path=tmp_path / "control.jsonl",
        agent_sync=lambda *_a: "off",
        agent_sync_async=False,
        capture_screen=capture,
        workspace_dir=workspace,
    )
    return svc, backend, provider, capture, cfg


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------
def test_agent_loop_observes_acts_scales_coords_and_speaks_final_reply(tmp_path):
    replies = [
        _reply("Mở notepad.", {"type": "open_app", "app": "notepad"}, done=False),
        _reply("Click vào đó.", {"type": "click", "x": 100, "y": 200}, done=False),
        _reply(
            "Kéo thả.",
            {"type": "drag", "x1": 10, "y1": 20, "x2": 320, "y2": 180, "duration": 0.4},
            done=False,
        ),
        _reply("Xong rồi nhé."),
    ]
    svc, backend, provider, capture, cfg = _service(tmp_path, replies=replies)
    cfg.vision.model = "vision-x"
    cfg.vision.detail = "low"
    seen_screen: list[bytes | None] = []
    seen_status: list[dict] = []

    def hook(_action):
        seen_screen.append(svc.latest_screen())
        seen_status.append(svc.status())

    backend.before_action = hook
    svc.set_permission(True)

    result = svc.handle_command("mở notepad rồi click và kéo thả")
    assert result.accepted is True
    st = _wait_idle(svc)
    job = st["job"]

    assert job["status"] == "done"
    assert job["mode"] == "agent"
    assert job["note"] == ""
    assert job["say"] == "Xong rồi nhé."
    assert [s["ok"] for s in job["steps"]] == [True, True, True]
    assert backend.actions == [
        ("open_app", "notepad"),
        ("click", 150, 300, "left", 1),
        ("drag", 15, 30, 480, 270, 0.4),
    ]
    # Ảnh chỉ nằm trong RAM lúc chạy, bị xoá khi xong; không base64 trong status/audit.
    assert seen_screen == [JPEG, JPEG, JPEG]
    assert all(s["has_screen"] is True for s in seen_status)
    encoded = base64.b64encode(JPEG).decode()
    assert all(encoded not in json.dumps(s) for s in seen_status)
    assert svc.latest_screen() is None
    assert st["has_screen"] is False
    audit_text = (tmp_path / "control.jsonl").read_text(encoding="utf-8")
    assert encoded not in audit_text
    audit = [json.loads(line) for line in audit_text.splitlines()]
    command = [r for r in audit if r["event"] == "command"][-1]
    assert command["mode"] == "agent" and command["status"] == "done"

    # Mỗi bước là một lượt xem ảnh mới; không gọi chat chữ.
    assert len(capture.calls) == 4
    assert capture.calls == [
        {"max_width": 1024, "quality": 70}
    ] * 4
    assert len(provider.image_calls) == 4
    assert "chat" not in provider.calls
    for call in provider.image_calls:
        assert call["image"] == JPEG
        assert call["model"] == "vision-x" and call["detail"] == "low"
        assert call["max_tokens"] == AGENT_MAX_TOKENS

    first_prompt = provider.image_calls[0]["messages"][1]["content"]
    assert "Lượt 1/8" in first_prompt
    assert "1280x720px" in first_prompt and "1920x1080px" in first_prompt
    second_prompt = provider.image_calls[1]["messages"][1]["content"]
    assert "open_app" in second_prompt and "OK" in second_prompt
    fourth_prompt = provider.image_calls[3]["messages"][1]["content"]
    assert "drag" in fourth_prompt and "Lượt 4/8" in fourth_prompt
    assert "→ OK: ok:drag" in fourth_prompt
    system = provider.image_calls[0]["messages"][0]["content"]
    assert "write_file" in system and "workspace" in system


def test_agent_done_first_turn_ignores_action_and_runs_nothing(tmp_path):
    provider = FakeProvider(
        reply=_plan({"type": "open_app", "app": "calculator"}),
        image_replies=[
            _reply("Mình là AI, không làm được lệnh đó.", {"type": "run_shell"}, done=True)
        ],
    )
    svc, backend, provider, capture, _cfg = _service(tmp_path, provider=provider)
    svc.set_permission(True)
    svc.handle_command("chạy shell")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "done"
    assert job["mode"] == "agent"
    assert job["say"] == "Mình là AI, không làm được lệnh đó."
    assert job["steps"] == []
    assert backend.actions == []
    assert len(capture.calls) == 1 and len(provider.image_calls) == 1
    assert "chat" not in provider.calls


def test_agent_done_without_say_uses_default_done_reply(tmp_path):
    provider = FakeProvider(
        reply="",
        image_replies=['{"done": true}'],
    )
    svc, backend, _provider, _capture, _cfg = _service(tmp_path, provider=provider)
    svc.set_permission(True)
    svc.handle_command("mở notepad")
    st = _wait_idle(svc)
    assert st["job"]["status"] == "done"
    assert st["job"]["say"] == DONE_SAY
    assert backend.actions == []


def test_agent_falls_back_to_text_plan_when_capture_fails(tmp_path):
    capture = FakeCapture(error=CaptureUnavailable("không có màn hình"))
    provider = FakeProvider(
        reply=_plan({"type": "open_app", "app": "calculator"}, say="Đã mở máy tính."),
        image_replies=[_reply("Xong.")],
    )
    svc, backend, provider, capture, _cfg = _service(
        tmp_path, provider=provider, capture=capture
    )
    svc.set_permission(True)
    svc.handle_command("mở máy tính")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "done"
    assert job["mode"] == "plan"
    assert "Không chụp được màn hình" in job["note"]
    assert job["say"] == "Đã mở máy tính."
    assert backend.actions == [("open_app", "calculator")]
    assert len(capture.calls) == 1
    assert provider.image_calls == []
    assert provider.calls == ["chat"]
    assert svc.latest_screen() is None


def test_agent_falls_back_to_text_plan_when_chat_image_fails_first_turn(tmp_path):
    provider = FakeProvider(
        reply=_plan({"type": "open_app", "app": "notepad"}, say="Đã mở notepad."),
        image_error=ProviderError("model không xem ảnh"),
    )
    svc, backend, provider, capture, _cfg = _service(tmp_path, provider=provider)
    svc.set_permission(True)
    svc.handle_command("mở notepad")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "done"
    assert job["mode"] == "plan"
    assert "Model chưa xem được ảnh" in job["note"]
    assert backend.actions == [("open_app", "notepad")]
    assert len(capture.calls) == 1
    assert len(provider.image_calls) == 1
    assert "chat" in provider.calls
    assert svc.latest_screen() is None


def test_agent_falls_back_when_first_reply_is_not_json(tmp_path):
    provider = FakeProvider(
        reply=_plan({"type": "open_app", "app": "notepad"}, say="Đã mở notepad."),
        image_replies=["không phải json"],
    )
    svc, backend, provider, _capture, _cfg = _service(tmp_path, provider=provider)
    svc.set_permission(True)
    svc.handle_command("mở notepad")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "done"
    assert job["mode"] == "plan"
    assert "Bước đầu chưa đọc được" in job["note"]
    assert backend.actions == [("open_app", "notepad")]
    assert len(provider.image_calls) == 1
    assert "chat" in provider.calls


def test_agent_error_after_an_action_is_not_replaced_by_legacy_plan(tmp_path):
    provider = FakeProvider(
        reply=_plan({"type": "open_app", "app": "calculator"}),
        image_replies=[
            _reply("Mở notepad.", {"type": "open_app", "app": "notepad"}, done=False),
            "rác không phải json",
        ],
    )
    svc, backend, provider, capture, _cfg = _service(tmp_path, provider=provider)
    svc.set_permission(True)
    svc.handle_command("mở notepad")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "error"
    assert job["mode"] == "agent"
    assert job["note"] == ""
    assert job["say"] == DEFAULT_SAY
    assert "JSON" in job["error"]
    assert [s["ok"] for s in job["steps"]] == [True]
    assert backend.actions == [("open_app", "notepad")]
    assert len(capture.calls) == 2 and len(provider.image_calls) == 2
    assert "chat" not in provider.calls
    assert svc.latest_screen() is None


def test_agent_chat_image_error_after_first_action_stops_job(tmp_path):
    class FlakyVision(FakeProvider):
        def chat_image(self, messages, image_jpeg, *, model="", detail="auto", max_tokens=120):
            if self.image_calls:
                self.calls.append("chat_image_error")
                raise ProviderError("mất kết nối giữa chừng")
            return super().chat_image(
                messages,
                image_jpeg,
                model=model,
                detail=detail,
                max_tokens=max_tokens,
            )

    provider = FlakyVision(
        reply=_plan({"type": "open_app", "app": "calculator"}),
        image_replies=[
            _reply("Mở notepad.", {"type": "open_app", "app": "notepad"}, done=False)
        ],
    )
    svc, backend, provider, capture, _cfg = _service(tmp_path, provider=provider)
    svc.set_permission(True)
    svc.handle_command("mở notepad")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "error"
    assert job["mode"] == "agent"
    assert "mất kết nối giữa chừng" in job["error"]
    assert job["say"] == "Mình không xem tiếp được màn hình."
    assert [s["ok"] for s in job["steps"]] == [True]
    assert backend.actions == [("open_app", "notepad")]
    assert len(capture.calls) == 2
    assert "chat" not in provider.calls
    assert svc.latest_screen() is None


# ---------------------------------------------------------------------------
# VALORANT foreground protections
# ---------------------------------------------------------------------------
def test_agent_skips_capture_when_valorant_foreground(tmp_path):
    backend = FakeDesktop(foreground=VALORANT)
    provider = FakeProvider(
        reply=_plan({"type": "open_app", "app": "calculator"}, say="Đã mở máy tính."),
        image_replies=[_reply("Xong.")],
    )
    svc, backend, provider, capture, _cfg = _service(
        tmp_path, backend=backend, provider=provider
    )
    svc.set_permission(True)
    svc.handle_command("mở máy tính")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "done"
    assert job["mode"] == "plan"
    assert "VALORANT đang foreground" in job["note"]
    assert capture.calls == []
    assert provider.image_calls == []
    assert backend.actions == [("open_app", "calculator")]


def test_agent_captures_when_valorant_block_disabled(tmp_path):
    backend = FakeDesktop(foreground=VALORANT)
    provider = FakeProvider(
        reply="",
        image_replies=[_reply("Mình là AI, đang xem màn hình.")],
    )
    svc, backend, provider, capture, _cfg = _service(
        tmp_path,
        backend=backend,
        provider=provider,
        block_in_valorant=False,
    )
    svc.set_permission(True)
    svc.handle_command("xem màn hình")
    st = _wait_idle(svc)
    assert st["job"]["status"] == "done"
    assert st["job"]["mode"] == "agent"
    assert len(capture.calls) == 1 and len(provider.image_calls) == 1


def test_agent_stops_without_capturing_game_if_valorant_appears_mid_job(tmp_path):
    backend = FakeDesktop()
    provider = FakeProvider(
        reply=_plan({"type": "open_app", "app": "calculator"}),
        image_replies=[
            _reply("Mở notepad.", {"type": "open_app", "app": "notepad"}, done=False),
            _reply("Xong."),
        ],
    )
    svc, backend, provider, capture, _cfg = _service(
        tmp_path, backend=backend, provider=provider
    )

    def hook(action):
        if action[0] == "open_app":
            backend.foreground = VALORANT

    backend.before_action = hook
    svc.set_permission(True)
    svc.handle_command("mở notepad")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "error"
    assert job["mode"] == "agent"
    assert "VALORANT" in job["error"]
    assert [s["ok"] for s in job["steps"]] == [True]
    assert backend.actions == [("open_app", "notepad")]
    assert len(capture.calls) == 1
    assert len(provider.image_calls) == 1
    assert "chat" not in provider.calls
    assert svc.latest_screen() is None


# ---------------------------------------------------------------------------
# Stop, limits, provider compatibility
# ---------------------------------------------------------------------------
def test_agent_stop_during_settle_wait_cancels_remaining_steps(tmp_path):
    provider = FakeProvider(
        reply=_plan({"type": "open_app", "app": "calculator"}),
        image_replies=[
            _reply("Mở notepad.", {"type": "open_app", "app": "notepad"}, done=False),
            _reply("Mở máy tính.", {"type": "open_app", "app": "calculator"}, done=False),
            _reply("Xong."),
        ],
    )
    svc, backend, provider, capture, _cfg = _service(
        tmp_path, provider=provider, settle_ms=2000
    )
    svc.set_permission(True)
    svc.handle_command("mở notepad rồi mở máy tính")
    _wait_until(lambda: bool(svc.status()["job"] and svc.status()["job"]["steps"]))
    svc.stop("test dừng giữa chừng")
    st = _wait_idle(svc)
    assert st["enabled"] is False
    assert st["job"]["status"] == "stopped"
    assert backend.actions == [("open_app", "notepad")]
    assert len(capture.calls) == 1 and len(provider.image_calls) == 1
    assert st["has_screen"] is False and svc.latest_screen() is None


def test_agent_stops_at_max_steps_without_done(tmp_path):
    provider = FakeProvider(
        reply="",
        image_replies=[
            _reply("Mở notepad.", {"type": "open_app", "app": "notepad"}, done=False),
            _reply("Gõ chữ.", {"type": "type_text", "text": "xin chào"}, done=False),
        ],
    )
    svc, backend, provider, capture, _cfg = _service(
        tmp_path, provider=provider, max_steps=2
    )
    svc.set_permission(True)
    svc.handle_command("mở notepad rồi gõ xin chào")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "done"
    assert job["say"] == "Xong 2 thao tác."
    assert [s["ok"] for s in job["steps"]] == [True, True]
    assert backend.actions == [("open_app", "notepad"), ("type_text", "xin chào")]
    assert len(capture.calls) == 2 and len(provider.image_calls) == 2
    assert "Lượt 2/2" in provider.image_calls[1]["messages"][1]["content"]


def test_agent_works_with_legacy_provider_without_max_tokens(tmp_path):
    inner = FakeProvider(
        reply="",
        image_replies=[_reply("Mình là AI, đã xem xong.")],
    )

    class LegacyVisionProvider:
        def chat(self, messages):
            return inner.chat(messages)

        def chat_image(self, messages, image_jpeg, *, model="", detail="auto"):
            return inner.chat_image(
                messages, image_jpeg, model=model, detail=detail
            )

    svc, backend, _provider, capture, _cfg = _service(
        tmp_path, provider=LegacyVisionProvider()
    )
    svc.set_permission(True)
    svc.handle_command("xem màn hình")
    st = _wait_idle(svc)
    assert st["job"]["status"] == "done"
    assert st["job"]["say"] == "Mình là AI, đã xem xong."
    assert backend.actions == []
    assert len(capture.calls) == 1 and len(inner.image_calls) == 1
    assert inner.last_image_max_tokens == 120  # mặc định của provider


# ---------------------------------------------------------------------------
# File actions inside workspace
# ---------------------------------------------------------------------------
def test_agent_file_actions_run_inside_workspace(tmp_path):
    workspace = tmp_path / "workspace"
    replies = [
        _reply(
            "Ghi file.",
            {"type": "write_file", "path": "ghichu.txt", "content": "Xin chào"},
            done=False,
        ),
        _reply(
            "Thêm dòng.",
            {"type": "append_file", "path": "ghichu.txt", "content": "\nDòng 2"},
            done=False,
        ),
        _reply(
            "Đọc lại.",
            {"type": "read_file", "path": "ghichu.txt"},
            done=False,
        ),
        _reply("Liệt kê.", {"type": "list_files", "path": ""}, done=False),
        _reply("Xong workspace."),
    ]
    svc, backend, provider, _capture, _cfg = _service(
        tmp_path, replies=replies, workspace=workspace
    )
    svc.set_permission(True)
    svc.handle_command("ghi chú rồi đọc lại")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "done"
    assert job["say"] == "Xong workspace."
    assert [s["ok"] for s in job["steps"]] == [True, True, True, True]
    assert backend.actions == []

    saved = (workspace / "ghichu.txt").read_text(encoding="utf-8")
    assert saved == "Xin chào\nDòng 2"
    details = [s["detail"] for s in job["steps"]]
    assert "Đã ghi 8 ký tự vào ghichu.txt" in details[0]
    assert "Đã thêm 7 ký tự vào ghichu.txt" in details[1]
    assert details[2].startswith("Nội dung ghichu.txt (15 ký tự):")
    assert "Dòng 2" in details[2]
    assert "ghichu.txt" in details[3]
    # Lượt sau thấy lịch sử các thao tác trước (kể cả nội dung đã đọc).
    last_prompt = provider.image_calls[-1]["messages"][1]["content"]
    assert "write_file" in last_prompt and "read_file" in last_prompt
    assert "Dòng 2" in last_prompt
    assert "write_file" in provider.image_calls[0]["messages"][0]["content"]


def test_agent_read_file_is_truncated_in_step_and_history(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    (workspace / "long.txt").write_text("A" * 3000, encoding="utf-8")
    replies = [
        _reply("Đọc file dài.", {"type": "read_file", "path": "long.txt"}, done=False),
        _reply("Xong."),
    ]
    svc, _backend, provider, _capture, _cfg = _service(
        tmp_path, replies=replies, workspace=workspace
    )
    svc.set_permission(True)
    svc.handle_command("đọc long.txt")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "done"
    detail = job["steps"][0]["detail"]
    assert len(detail) <= MAX_READ_RESULT_CHARS
    assert detail.endswith("…")
    assert detail.startswith("Nội dung long.txt (3000 ký tự):")
    history_prompt = provider.image_calls[1]["messages"][1]["content"]
    assert "A" * 2500 not in history_prompt  # lịch sử cũng bị cắt ngắn
    assert "…" in history_prompt


def test_agent_with_allow_files_false_blocks_file_actions(tmp_path):
    workspace = tmp_path / "workspace"
    replies = [
        _reply(
            "Ghi file.",
            {"type": "write_file", "path": "a.txt", "content": "x"},
            done=False,
        ),
    ]
    svc, backend, provider, _capture, _cfg = _service(
        tmp_path,
        replies=replies,
        workspace=workspace,
        allow_files=False,
        screen_feedback=False,
        plan_reply=_plan({"type": "write_file", "path": "a.txt", "content": "x"}),
    )
    svc.set_permission(True)
    svc.handle_command("ghi file a.txt")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "error"
    assert job["mode"] == "plan"
    assert backend.actions == []
    assert not (workspace / "a.txt").exists()
    assert "tắt trong cấu hình" in job["error"]
    assert provider.image_calls == []


def test_agent_with_allow_files_false_prompt_omits_file_actions(tmp_path):
    provider = FakeProvider(
        reply=_plan({"type": "open_app", "app": "notepad"}),
        image_replies=[
            _reply(
                "Ghi file.",
                {"type": "write_file", "path": "a.txt", "content": "x"},
                done=False,
            )
        ],
    )
    svc, backend, provider, _capture, _cfg = _service(
        tmp_path,
        provider=provider,
        allow_files=False,
        workspace=tmp_path / "workspace",
    )
    svc.set_permission(True)
    svc.handle_command("ghi file")
    st = _wait_idle(svc)
    job = st["job"]
    # Bước đầu bị từ chối (file tắt) → fallback sang kế hoạch chữ; prompt không có file action.
    assert job["mode"] == "plan"
    assert "Bước đầu chưa đọc được" in job["note"]
    system = provider.image_calls[0]["messages"][0]["content"]
    assert "write_file" not in system
    assert "đang TẮT trong cấu hình" in system
    assert backend.actions == [("open_app", "notepad")]


def test_agent_file_actions_are_rechecked_when_allow_files_turns_off_mid_job(tmp_path):
    workspace = tmp_path / "workspace"
    replies = [
        _reply("Mở notepad.", {"type": "open_app", "app": "notepad"}, done=False),
        _reply(
            "Ghi file.",
            {"type": "write_file", "path": "a.txt", "content": "x"},
            done=False,
        ),
        _reply("Xong."),
    ]
    svc, backend, _provider, _capture, cfg = _service(
        tmp_path, replies=replies, workspace=workspace
    )

    def hook(action):
        if action[0] == "open_app":
            cfg.control.allow_files = False

    backend.before_action = hook
    svc.set_permission(True)
    svc.handle_command("mở notepad rồi ghi file")
    st = _wait_idle(svc)
    job = st["job"]
    assert job["status"] == "error"
    assert job["mode"] == "agent"
    assert "file" in job["error"].lower()
    assert [s["ok"] for s in job["steps"]] == [True, False]
    assert backend.actions == [("open_app", "notepad")]
    assert not (workspace / "a.txt").exists()
    assert svc.latest_screen() is None


# ---------------------------------------------------------------------------
# agent.py unit tests
# ---------------------------------------------------------------------------
def test_parse_agent_step_handles_done_action_and_errors():
    step = parse_agent_step(
        "```json\n"
        + json.dumps(
            {
                "say": "Mở notepad nhé.",
                "done": False,
                "action": {"type": "open_app", "app": "notepad"},
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    assert step.error == ""
    assert step.done is False and step.say == "Mở notepad nhé."
    assert step.action == {"type": "open_app", "app": "notepad"}

    # done=true (kể cả dạng chuỗi) bỏ qua action.
    done = parse_agent_step(
        json.dumps(
            {
                "say": "Xong rồi.",
                "done": "true",
                "action": {"type": "run_shell", "cmd": "del *"},
            },
            ensure_ascii=False,
        )
    )
    assert done.error == "" and done.done is True and done.action is None
    assert done.say == "Xong rồi."

    default_done = parse_agent_step('{"done": true}')
    assert default_done.done is True and default_done.say == DONE_SAY

    missing = parse_agent_step('{"say": "Ừ để xem.", "done": false}')
    assert missing.action is None and "action" in missing.error
    assert missing.say == "Ừ để xem."

    bad = parse_agent_step(
        json.dumps(
            {
                "say": "Chạy shell.",
                "done": False,
                "action": {"type": "run_shell", "cmd": "whoami"},
            }
        )
    )
    assert bad.action is None and bad.say == DENIED_SAY and bad.error

    not_json = parse_agent_step("xin chào")
    assert not_json.action is None and not_json.say == DEFAULT_SAY and not_json.error
    assert parse_agent_step(None).error  # type: ignore[arg-type]

    file_step = parse_agent_step(
        json.dumps(
            {
                "say": "Ghi.",
                "done": False,
                "action": {"type": "write_file", "path": "a.txt", "content": "x"},
            }
        ),
        allow_files=False,
    )
    assert file_step.action is None and file_step.error and file_step.say == DENIED_SAY


def test_parse_agent_step_caps_say_to_15_words():
    words = " ".join(f"từ{i}" for i in range(30))
    step = parse_agent_step(
        json.dumps(
            {
                "say": words,
                "done": False,
                "action": {"type": "open_app", "app": "notepad"},
            },
            ensure_ascii=False,
        )
    )
    assert step.action is not None and len(step.say.split()) <= 15


def test_build_agent_messages_includes_history_and_limits():
    messages = build_agent_messages(
        "mở notepad",
        persona="Bạn là May.",
        ai_name="May",
        max_steps=5,
        step_index=1,
        history=[
            {
                "step": 1,
                "action": {"type": "open_app", "app": "notepad"},
                "ok": True,
                "detail": "Đã mở notepad",
            },
            {
                "step": 2,
                "action": {"type": "read_file", "path": "note.txt"},
                "ok": True,
                "detail": "A" * 5000,
            },
        ],
        frame_size=(1280, 720),
        screen_size=(1920, 1080),
        allow_files=True,
    )
    assert messages[0]["role"] == "system" and messages[1]["role"] == "user"
    system = messages[0]["content"]
    assert "Bạn là May." in system
    assert "write_file" in system and "workspace" in system
    assert "list_files" in system and "drag" in system
    user = messages[1]["content"]
    assert "Lượt 2/5" in user
    assert "1280x720px" in user and "1920x1080px" in user
    assert "open_app" in user and "Đã mở notepad" in user
    assert "A" * 3000 not in user
    assert "…" in user

    no_files = build_agent_messages(
        "mở notepad", max_steps=99, step_index=15, allow_files=False
    )
    assert "write_file" not in no_files[0]["content"]
    assert "đang TẮT trong cấu hình" in no_files[0]["content"]
    assert "Lượt 16/15" in no_files[1]["content"]
    assert "Ảnh chụp màn hình hiện tại được đính kèm." in no_files[1]["content"]


def test_scale_point_and_scale_action():
    assert scale_point(100, 200, (1280, 720), (1920, 1080)) == (150, 300)
    assert scale_point(1279, 719, (1280, 720), (1920, 1080)) == (1919, 1079)
    # Kẹp trong màn hình, không vượt quá biên.
    assert scale_point(99999, -50, (1280, 720), (1920, 1080)) == (1919, 0)
    assert scale_point(10, 20, (0, 0), (1920, 1080)) == (10, 20)
    assert scale_point("x", 20, (1280, 720), (1920, 1080)) == (0, 0)

    click = {"type": "click", "x": 100, "y": 200, "button": "left", "clicks": 1}
    move = {"type": "move", "x": 10, "y": 20}
    drag = {
        "type": "drag",
        "x1": 10,
        "y1": 20,
        "x2": 320,
        "y2": 180,
        "duration": 0.4,
    }
    other = {"type": "type_text", "text": "xin chào"}
    scaled = scale_action(click, frame_size=(1280, 720), screen_size=(1920, 1080))
    assert scaled == {
        "type": "click",
        "x": 150,
        "y": 300,
        "button": "left",
        "clicks": 1,
    }
    assert click["x"] == 100  # không sửa action gốc
    assert scale_action(move, frame_size=(1280, 720), screen_size=(1920, 1080)) == {
        "type": "move",
        "x": 15,
        "y": 30,
    }
    assert scale_action(drag, frame_size=(1280, 720), screen_size=(1920, 1080)) == {
        "type": "drag",
        "x1": 15,
        "y1": 30,
        "x2": 480,
        "y2": 270,
        "duration": 0.4,
    }
    assert (
        scale_action(other, frame_size=(1280, 720), screen_size=(1920, 1080))
        == other
    )
    assert (
        scale_action(click, frame_size=(0, 0), screen_size=(1920, 1080))["x"] == 100
    )


# ---------------------------------------------------------------------------
# planner.py file toggle + drag/new apps in text mode
# ---------------------------------------------------------------------------
def test_plan_prompt_mentions_files_only_when_allowed():
    with_files = build_control_messages("ghi chú", allow_files=True)[0]["content"]
    without = build_control_messages("ghi chú", allow_files=False)[0]["content"]
    assert "write_file" in with_files and "workspace" in with_files
    assert "write_file" not in without
    assert "đang TẮT trong cấu hình" in without
    assert "drag" in with_files and "f5" in with_files


def test_plan_command_accepts_drag_and_new_apps_and_workspace_files(tmp_path):
    provider = FakeProvider(
        reply=_plan(
            {"type": "open_app", "app": "firefox"},
            {"type": "drag", "x1": 1, "y1": 2, "x2": 30, "y2": 40, "duration": 0.2},
            {"type": "write_file", "path": "note.txt", "content": "xin chào"},
        )
    )
    plan = plan_command(provider, "làm gì đó", max_steps=5)
    assert plan.error == ""
    assert [a["type"] for a in plan.actions] == ["open_app", "drag", "write_file"]
    assert plan.actions[0]["app"] == "firefox"

    blocked = plan_command(
        FakeProvider(reply=_plan({"type": "write_file", "path": "a.txt", "content": "x"})),
        "ghi file",
        allow_files=False,
    )
    assert blocked.actions == [] and blocked.error and blocked.say == DENIED_SAY

    empty = plan_command(
        FakeProvider(reply=json.dumps({"say": "", "actions": []})), "không làm gì"
    )
    assert empty.actions == [] and empty.say == EMPTY_SAY


def test_validate_action_file_size_guard_matches_workspace_limits():
    assert len("x" * MAX_CONTENT_CHARS) == MAX_CONTENT_CHARS
    assert validate_action(
        {"type": "write_file", "path": "a.txt", "content": "x" * MAX_CONTENT_CHARS}
    )["content"] == "x" * MAX_CONTENT_CHARS
    with pytest.raises(PlanError):
        validate_action(
            {"type": "write_file", "path": "a.txt", "content": "x" * (MAX_CONTENT_CHARS + 1)}
        )
    with pytest.raises(WorkspaceError):
        WorkspaceFiles(Path("/tmp/does-not-matter")).read_file("../x.txt")
