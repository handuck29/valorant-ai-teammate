import os
import subprocess
import sys
from pathlib import Path

from starlette.testclient import TestClient

from vat.pc_agent.server import create_agent_app

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    return env


def test_pc_agent_module_runs_help():
    proc = subprocess.run(
        [sys.executable, "-m", "vat.pc_agent", "--help"],
        capture_output=True, text=True, timeout=60, env=_env(),
    )
    assert proc.returncode == 0
    assert "--port" in proc.stdout and "--token" in proc.stdout


def test_pc_ctl_help_lists_commands():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "pc_ctl.py"), "--help"],
        capture_output=True, text=True, timeout=60, env=_env(),
    )
    assert proc.returncode == 0
    for cmd in ("health", "status", "ls", "read", "write", "patch", "run", "start", "stop", "logs", "permission"):
        assert cmd in proc.stdout


def test_pc_ctl_exits_nonzero_when_agent_unreachable():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "pc_ctl.py"),
         "--url", "http://127.0.0.1:9", "--token", "x", "status"],
        capture_output=True, text=True, timeout=60, env=_env(),
    )
    assert proc.returncode == 2
    assert "Không kết nối được" in proc.stderr


def test_pc_ctl_health_against_live_app(tmp_path):
    """Drive the agent the same way the assistant will on the user's PC."""
    app = create_agent_app(tmp_path, "tok")
    client = TestClient(app)  # in-process smoke of the endpoints pc_ctl calls
    body = client.get("/health").json()
    assert body["ok"] is True and body["agent"]


def _load_pc_ctl():
    import importlib.util

    spec = importlib.util.spec_from_file_location("pc_ctl", ROOT / "scripts" / "pc_ctl.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeClient:
    calls: list[tuple[str, object]] = []

    def __init__(self, url, token):
        self.url = url

    def run(self, argv, *, timeout_s=120.0):
        _FakeClient.calls.append(("run", argv))
        return {"ok": True, "stdout": "5 passed\n", "stderr": "", "returncode": 0,
                "duration_s": 0.1, "timed_out": False}

    def start(self, argv=None, *, name="vat"):
        _FakeClient.calls.append(("start", argv))
        return {"ok": True, "pid": 1}

    def status(self):
        _FakeClient.calls.append(("status", None))
        return {"ok": True}

    def permission(self, action="status", *, minutes=0.0):
        _FakeClient.calls.append(("permission", (action, minutes)))
        return {"ok": True, "enabled": action == "on"}


def test_pc_ctl_run_dispatches_argv(monkeypatch, capsys):
    mod = _load_pc_ctl()
    _FakeClient.calls = []
    monkeypatch.setattr(mod, "AgentClient", _FakeClient)
    rc = mod.main(["--token", "t", "run", "--", sys.executable, "-m", "pytest", "-q"])
    assert rc == 0
    assert _FakeClient.calls == [("run", [sys.executable, "-m", "pytest", "-q"])]
    out = capsys.readouterr().out
    assert "5 passed" in out and '"returncode": 0' in out


def test_pc_ctl_run_without_dashdash(monkeypatch):
    mod = _load_pc_ctl()
    _FakeClient.calls = []
    monkeypatch.setattr(mod, "AgentClient", _FakeClient)
    assert mod.main(["--token", "t", "run", "python", "-m", "pytest", "-q"]) == 0
    assert _FakeClient.calls == [("run", ["python", "-m", "pytest", "-q"])]


def test_pc_ctl_start_dispatches_argv(monkeypatch):
    mod = _load_pc_ctl()
    _FakeClient.calls = []
    monkeypatch.setattr(mod, "AgentClient", _FakeClient)
    assert mod.main(["--token", "t", "start", "--", "-m", "vat", "--config", "config.toml"]) == 0
    assert _FakeClient.calls == [("start", ["-m", "vat", "--config", "config.toml"])]


def test_pc_ctl_status_still_dispatches(monkeypatch):
    mod = _load_pc_ctl()
    _FakeClient.calls = []
    monkeypatch.setattr(mod, "AgentClient", _FakeClient)
    assert mod.main(["--token", "t", "status"]) == 0
    assert _FakeClient.calls == [("status", None)]


def test_pc_ctl_permission_actions_dispatch(monkeypatch, capsys):
    mod = _load_pc_ctl()
    _FakeClient.calls = []
    monkeypatch.setattr(mod, "AgentClient", _FakeClient)
    assert mod.main(["--token", "t", "permission"]) == 0
    assert mod.main(["--token", "t", "permission", "status"]) == 0
    assert mod.main(["--token", "t", "permission", "on", "--minutes", "10"]) == 0
    assert mod.main(["--token", "t", "permission", "off"]) == 0
    assert _FakeClient.calls == [
        ("permission", ("status", 0.0)),
        ("permission", ("status", 0.0)),
        ("permission", ("on", 10.0)),
        ("permission", ("off", 0.0)),
    ]
    out = capsys.readouterr().out
    assert '"enabled": false' in out and '"enabled": true' in out


def test_pc_ctl_permission_rejects_unknown_action(monkeypatch):
    import pytest

    mod = _load_pc_ctl()
    with pytest.raises(SystemExit) as exc:
        mod.main(["--token", "t", "permission", "maybe"])
    assert exc.value.code == 2


def test_agent_client_permission_builds_requests():
    mod = _load_pc_ctl()
    client = mod.AgentClient("http://127.0.0.1:8790", "tok")
    calls = []

    def fake_request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return {"ok": True}

    client.request = fake_request
    client.permission("status")
    client.permission("on", minutes=15)
    client.permission("off")
    client.permission("ON", minutes=0.5)
    assert calls == [
        ("GET", "/api/permission", {}),
        ("POST", "/api/permission", {"json_body": {"enabled": True, "ttl_s": 900.0}}),
        ("POST", "/api/permission", {"json_body": {"enabled": False}}),
        ("POST", "/api/permission", {"json_body": {"enabled": True, "ttl_s": 30.0}}),
    ]


def test_launcher_bat_files_exist_and_reference_real_modules():
    for name in ("start_pc_agent.bat", "run.bat"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert ".venv" in text and "cd /d" in text
    agent = (ROOT / "scripts" / "start_pc_agent.bat").read_text(encoding="utf-8")
    assert "vat.pc_agent" in agent and "8790" in agent
    run = (ROOT / "scripts" / "run.bat").read_text(encoding="utf-8")
    assert "-m vat" in run
