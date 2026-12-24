"""Dashboard: công tắc quyền điều khiển máy, lệnh, dừng khẩn cấp, giới hạn."""

from __future__ import annotations

import json
import threading
import time
import tomllib
from pathlib import Path

from starlette.testclient import TestClient

from vat.config import GateConfig, MayConfig, load_config
from vat.control.permission import ControlPermission
from vat.control.service import ControlService
from vat.pipeline.gate import Gate
from vat.pipeline.session import CostMeter, Session
from vat.providers.fake import FakeProvider
from vat.ui.server import AppState, create_app, ensure_control

PLAN = json.dumps(
    {
        "say": "Đã mở notepad.",
        "actions": [{"type": "open_app", "app": "notepad"}],
    },
    ensure_ascii=False,
)


class FakeDesktop:
    name = "fake"

    def __init__(self, *, available: bool = True, foreground: str = "") -> None:
        self._available = available
        self.foreground = foreground
        self.actions: list[tuple] = []
        self.released = 0
        self.before_action = None
        self._lock = threading.Lock()

    def available(self) -> tuple[bool, str]:
        if self._available:
            return True, ""
        return False, "backend giả không khả dụng"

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


def _setup(
    tmp_path,
    monkeypatch,
    *,
    allow_lan: bool = False,
    available: bool = True,
    reply: str = PLAN,
):
    cfg = load_config(tmp_path / "c.toml")
    cfg.control.step_delay_ms = 0
    cfg.control.screen_feedback = False  # kế hoạch chữ, không chụp màn hình thật
    cfg.control.agent_url = ""
    cfg.ui.allow_lan = allow_lan
    cfg.ui.token = "tok"
    backend = FakeDesktop(available=available)
    monkeypatch.setattr("vat.control.service.create_backend", lambda: backend)
    provider = FakeProvider(reply=reply)
    says: list[str] = []
    events: list[tuple[str, str, str]] = []
    state = AppState(
        config=cfg,
        session=Session(GateConfig()),
        gate=Gate(MayConfig()),
        transcript=[],
        cost=CostMeter(),
        config_path=tmp_path / "c.toml",
        control_provider_getter=lambda: provider,
        control_audit_path=tmp_path / "control.jsonl",
        say_sink=says.append,
    )
    client = TestClient(create_app(state))
    return client, state, backend, provider, says, events


def _wait_idle(client: TestClient, timeout: float = 3.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get("/api/control").json()
        if not body["busy"]:
            return body
        time.sleep(0.005)
    raise AssertionError("job điều khiển không kết thúc kịp")


def test_index_html_has_single_control_toggle_and_emergency_stop():
    html = (
        Path(__file__).resolve().parent.parent
        / "src" / "vat" / "ui" / "static" / "index.html"
    ).read_text(encoding="utf-8")
    assert html.count('id="controlToggle"') == 1
    for element_id in (
        "controlSection",
        "controlToggle",
        "controlState",
        "controlMeta",
        "controlBadge",
        "controlCommand",
        "btnControlRun",
        "btnControlStop",
        "controlJob",
        "controlMinutes",
        "controlMaxSteps",
        "controlStepDelay",
        "controlSettle",
        "controlScreenFeedback",
        "controlAllowFiles",
        "controlAllowVoice",
        "controlBlockValorant",
        "controlScreen",
        "controlScreenWrap",
    ):
        assert f'id="{element_id}"' in html, element_id
    # Một công tắc duy nhất cho toàn bộ quyền điều khiển máy.
    assert html.count('type="checkbox"') >= 1
    for route in (
        "/api/control/permission",
        "/api/control/command",
        "/api/control/stop",
        "/api/control/screen",
    ):
        assert route in html
    assert "Dừng khẩn cấp" in html
    assert "RAM" in html


def test_control_defaults_off_and_limits_reported(tmp_path, monkeypatch):
    client, state, backend, _provider, _says, _events = _setup(tmp_path, monkeypatch)
    body = client.get("/api/control").json()
    assert body["enabled"] is False and body["available"] is True
    assert body["backend"] == "fake" and body["busy"] is False
    assert body["job"] is None
    assert body["limits"] == {
        "session_minutes": 15.0,
        "max_steps": 8,
        "step_delay_ms": 0,
        "screen_feedback": False,
        "settle_ms": 250,
        "allow_files": True,
        "allow_voice": True,
        "block_in_valorant": True,
    }

    status = client.get("/api/status").json()
    assert status["control"]["enabled"] is False
    assert status["control_limits"]["session_minutes"] == 15.0
    assert status["control_limits"]["max_steps"] == 8

    # Quyền tắt: lệnh bị từ chối 403 và không chạm backend.
    r = client.post("/api/control/command", json={"text": "mở notepad"})
    assert r.status_code == 403
    denied = r.json()
    assert denied["ok"] is False and denied["reason"] == "disabled"
    assert "dashboard" in denied["error"].lower()
    assert denied["enabled"] is False
    assert backend.actions == []
    assert not (tmp_path / "control.jsonl").exists()

    # Config công khai không chứa cờ enabled.
    public = client.get("/api/config").json()
    assert "enabled" not in public["control"]


def test_control_permission_toggle_and_command_roundtrip(tmp_path, monkeypatch):
    client, state, backend, _provider, says, _events = _setup(tmp_path, monkeypatch)
    r = client.post("/api/control/permission", json={"enabled": True})
    assert r.status_code == 200
    on = r.json()
    assert on["ok"] is True and on["enabled"] is True
    assert on["remaining_s"] > 0
    assert "bật" in on["message"].lower()
    assert on["limits"]["max_steps"] == 8

    r = client.post("/api/control/command", json={"text": "  mở notepad  "})
    assert r.status_code == 200
    started = r.json()
    assert started["ok"] is True and started["enabled"] is True
    assert started["job"]["source"] == "dashboard"
    assert started["job"]["text"] == "mở notepad"

    done = _wait_idle(client)
    job = done["job"]
    assert job["status"] == "done"
    assert job["say"] == "Đã mở notepad."
    assert [s["ok"] for s in job["steps"]] == [True]
    assert backend.actions == [("open_app", "notepad")]
    # Lệnh dashboard không tự đọc to qua TTS.
    assert says == []

    transcript = client.get("/api/transcript").json()
    assert any(
        entry["kind"] == "may" and entry["source"] == "control" and entry["text"] == "Đã mở notepad."
        for entry in transcript
    )

    audit_lines = [
        json.loads(line)
        for line in (tmp_path / "control.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert any(rec["event"] == "permission_on" for rec in audit_lines)
    command = [rec for rec in audit_lines if rec["event"] == "command"][-1]
    assert command["source"] == "dashboard" and command["status"] == "done"
    assert command["text"] == "mở notepad" and len(command["steps"]) == 1


def test_control_permission_bad_body_returns_400(tmp_path, monkeypatch):
    client, _state, backend, _provider, _says, _events = _setup(tmp_path, monkeypatch)
    for payload in ({}, {"enabled": "true"}, {"enabled": 1}, {"enabled": None}, []):
        r = client.post("/api/control/permission", json=payload)
        assert r.status_code == 400, payload
        assert r.json()["ok"] is False
    assert client.get("/api/control").json()["enabled"] is False
    assert backend.actions == []


def test_control_disabled_when_backend_unavailable(tmp_path, monkeypatch):
    client, _state, backend, _provider, _says, _events = _setup(
        tmp_path, monkeypatch, available=False
    )
    body = client.get("/api/control").json()
    assert body["available"] is False
    assert "khả dụng" in body["available_reason"]

    r = client.post("/api/control/permission", json={"enabled": True})
    assert r.status_code == 409
    err = r.json()
    assert err["ok"] is False and "khả dụng" in err["error"]
    assert err["enabled"] is False
    assert backend.actions == []

    r = client.post("/api/control/command", json={"text": "mở notepad"})
    assert r.status_code == 403
    assert backend.actions == []


def test_control_command_requires_text_and_rejects_busy(tmp_path, monkeypatch):
    started = threading.Event()
    proceed = threading.Event()
    client, _state, backend, _provider, _says, _events = _setup(tmp_path, monkeypatch)
    backend.before_action = lambda _action: (started.set(), proceed.wait(2.0))

    r = client.post("/api/control/command", json={"text": "   "})
    assert r.status_code == 400 and r.json()["ok"] is False
    assert "Thiếu lệnh" in r.json()["error"]
    r = client.post("/api/control/command", json={})
    assert r.status_code == 400

    client.post("/api/control/permission", json={"enabled": True})
    assert client.post("/api/control/command", json={"text": "mở notepad"}).status_code == 200
    assert started.wait(2.0)

    r = client.post("/api/control/command", json={"text": "mở máy tính"})
    assert r.status_code == 409
    busy = r.json()
    assert busy["ok"] is False and busy["reason"] == "busy"
    assert "lệnh khác" in busy["error"].lower()
    assert busy["busy"] is True

    proceed.set()
    done = _wait_idle(client)
    assert done["job"]["status"] == "done"
    assert backend.actions == [("open_app", "notepad")]


def test_control_stop_button_cancels_job_and_turns_permission_off(tmp_path, monkeypatch):
    started = threading.Event()
    proceed = threading.Event()
    reply = json.dumps(
        {
            "say": "Xong.",
            "actions": [
                {"type": "open_app", "app": "notepad"},
                {"type": "open_app", "app": "calculator"},
            ],
        },
        ensure_ascii=False,
    )
    client, state, backend, _provider, _says, _events = _setup(
        tmp_path, monkeypatch, reply=reply
    )
    backend.before_action = lambda _action: (started.set(), proceed.wait(2.0))

    client.post("/api/control/permission", json={"enabled": True})
    assert client.post("/api/control/command", json={"text": "mở notepad rồi máy tính"}).status_code == 200
    assert started.wait(2.0)

    r = client.post("/api/control/stop")
    assert r.status_code == 200
    stopped = r.json()
    assert stopped["ok"] is True and stopped["enabled"] is False
    assert "dừng khẩn cấp" in stopped["message"].lower()

    proceed.set()
    done = _wait_idle(client)
    assert done["job"]["status"] == "stopped"
    # Bước thứ hai không bao giờ chạy.
    assert backend.actions == [("open_app", "notepad")]
    assert backend.released >= 1
    audit = (tmp_path / "control.jsonl").read_text(encoding="utf-8")
    assert "permission_on" in audit and '"event": "stop"' in audit


def test_control_permission_off_mid_job_cancels_next_step(tmp_path, monkeypatch):
    started = threading.Event()
    proceed = threading.Event()
    reply = json.dumps(
        {
            "say": "Xong.",
            "actions": [
                {"type": "open_app", "app": "notepad"},
                {"type": "type_text", "text": "không được gõ"},
            ],
        },
        ensure_ascii=False,
    )
    client, _state, backend, _provider, _says, _events = _setup(
        tmp_path, monkeypatch, reply=reply
    )
    backend.before_action = lambda _action: (started.set(), proceed.wait(2.0))
    client.post("/api/control/permission", json={"enabled": True})
    client.post("/api/control/command", json={"text": "mở notepad rồi gõ"})
    assert started.wait(2.0)

    r = client.post("/api/control/permission", json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    proceed.set()
    done = _wait_idle(client)
    assert done["job"]["status"] == "stopped"
    assert backend.actions == [("open_app", "notepad")]


def test_control_routes_need_lan_token_when_exposed(tmp_path, monkeypatch):
    client, _state, _backend, _provider, _says, _events = _setup(
        tmp_path, monkeypatch, allow_lan=True
    )
    headers = {"X-VAT-Token": "tok"}
    assert client.post("/api/control/permission", json={"enabled": True}).status_code == 401
    assert client.post("/api/control/command", json={"text": "mở notepad"}).status_code == 401
    assert client.post("/api/control/stop", json={}).status_code == 401

    r = client.post("/api/control/permission", json={"enabled": True}, headers=headers)
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert client.post("/api/control/stop", json={}, headers=headers).status_code == 200


def test_control_screen_preview_route_and_token_guard(tmp_path, monkeypatch):
    jpeg = b"\xff\xd8\xff\xe0fake-screen-preview\xff\xd9"
    client, state, _backend, _provider, _says, _events = _setup(tmp_path, monkeypatch)

    # Chưa có ảnh → 404, không cache.
    r = client.get("/api/control/screen")
    assert r.status_code == 404
    assert "no-store" in r.headers.get("cache-control", "")

    service = ensure_control(state)
    client.post("/api/control/permission", json={"enabled": True})
    service._set_screen(jpeg)
    status = client.get("/api/control").json()
    assert status["enabled"] is True and status["has_screen"] is True
    assert "ZmFrZS1zY3JlZW4" not in json.dumps(status)  # không nhúng base64 vào status

    r = client.get("/api/control/screen")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert "no-store" in r.headers.get("cache-control", "")
    assert r.content == jpeg

    # Tắt quyền → xoá ảnh trong RAM ngay, kể cả khi còn set ảnh.
    service._set_screen(jpeg)
    client.post("/api/control/permission", json={"enabled": False})
    assert service.latest_screen() is None
    assert client.get("/api/control/screen").status_code == 404
    # Quyền tắt thì không bao giờ trả ảnh dù buffer có dữ liệu.
    service._set_screen(jpeg)
    assert client.get("/api/control/screen").status_code == 404
    service._clear_screen()

    # Khi mở LAN, ảnh màn hình cũng cần token như request đổi trạng thái.
    client_lan, state_lan, *_ = _setup(
        tmp_path / "lan", monkeypatch, allow_lan=True
    )
    (tmp_path / "lan").mkdir(exist_ok=True)
    lan_service = ensure_control(state_lan)
    lan_service.set_permission(True)
    lan_service._set_screen(jpeg)
    assert client_lan.get("/api/control/screen").status_code == 401
    ok = client_lan.get("/api/control/screen", headers={"X-VAT-Token": "tok"})
    assert ok.status_code == 200 and ok.content == jpeg


def test_control_screen_route_hides_image_after_permission_expiry(tmp_path, monkeypatch):
    jpeg = b"\xff\xd8\xff\xe0expired-frame\xff\xd9"
    client, state, backend, provider, _says, _events = _setup(tmp_path, monkeypatch)
    now = [1000.0]
    state.control = ControlService(
        permission=ControlPermission(clock=lambda: now[0]),
        config_provider=lambda: state.config,
        provider_getter=lambda: provider,
        backend=backend,
        clock=lambda: now[0],
        audit_path=tmp_path / "control.jsonl",
        agent_sync=lambda *_a: "off",
        agent_sync_async=False,
        capture_screen=lambda **_kw: None,
    )
    service = state.control
    service.set_permission(True, ttl_s=30.0)
    service._set_screen(jpeg)
    assert client.get("/api/control/screen").status_code == 200

    now[0] += 31.0
    r = client.get("/api/control/screen")
    assert r.status_code == 404
    assert "no-store" in r.headers.get("cache-control", "")
    assert service.latest_screen() is None
    assert service.status()["enabled"] is False


def test_control_config_update_persists_limits_not_enabled(tmp_path, monkeypatch):
    client, state, _backend, _provider, _says, _events = _setup(tmp_path, monkeypatch)
    r = client.post(
        "/api/config",
        json={
            "control": {
                "session_minutes": 45,
                "max_steps": 9,
                "step_delay_ms": 100,
                "screen_feedback": True,
                "settle_ms": 650,
                "allow_files": False,
                "allow_voice": False,
                "block_in_valorant": False,
                "enabled": True,
            }
        },
    )
    assert r.status_code == 200
    saved = r.json()["control"]
    assert saved["session_minutes"] == 45.0 and saved["max_steps"] == 9
    assert saved["step_delay_ms"] == 100
    assert saved["screen_feedback"] is True and saved["settle_ms"] == 650
    assert saved["allow_files"] is False
    assert saved["allow_voice"] is False and saved["block_in_valorant"] is False
    assert "enabled" not in saved

    raw = tomllib.loads((tmp_path / "c.toml").read_text(encoding="utf-8"))
    assert "enabled" not in raw["control"]
    assert raw["control"]["session_minutes"] == 45.0

    limits = client.get("/api/control").json()["limits"]
    assert limits == {
        "session_minutes": 45.0,
        "max_steps": 9,
        "step_delay_ms": 100,
        "screen_feedback": True,
        "settle_ms": 650,
        "allow_files": False,
        "allow_voice": False,
        "block_in_valorant": False,
    }
    # Đổi config không được tự bật quyền.
    assert state.control is None or state.control.status()["enabled"] is False

    # Giá trị ngoài khoảng bị kẹp.
    r = client.post(
        "/api/config",
        json={"control": {"session_minutes": 999, "max_steps": 0, "step_delay_ms": 99999,
                           "settle_ms": 99999}},
    )
    assert r.status_code == 200
    clamped = r.json()["control"]
    assert clamped["session_minutes"] == 120.0
    assert clamped["max_steps"] == 1
    assert clamped["step_delay_ms"] == 2000
    assert clamped["settle_ms"] == 3000


def test_control_voice_result_speaks_through_say_sink(tmp_path, monkeypatch):
    client, state, backend, _provider, says, _events = _setup(tmp_path, monkeypatch)
    service = ensure_control(state)
    client.post("/api/control/permission", json={"enabled": True})

    reply = service.handle_voice("May ơi mở notepad", gate=state.gate)
    assert reply is not None and reply.say == ""
    done = _wait_idle(client)
    assert done["job"]["status"] == "done" and done["job"]["source"] == "voice"
    assert backend.actions == [("open_app", "notepad")]
    assert says == ["Đã mở notepad."]


def test_control_voice_enable_refused_via_dashboard_only(tmp_path, monkeypatch):
    client, state, backend, _provider, _says, _events = _setup(tmp_path, monkeypatch)
    service = ensure_control(state)
    reply = service.handle_voice("May ơi bật quyền điều khiển", gate=state.gate)
    assert reply is not None and "dashboard" in reply.say.lower()
    assert client.get("/api/control").json()["enabled"] is False
    assert backend.actions == []
