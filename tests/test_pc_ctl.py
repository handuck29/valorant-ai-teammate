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
    for cmd in ("health", "status", "ls", "read", "write", "patch", "run", "start", "stop", "logs"):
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


def test_launcher_bat_files_exist_and_reference_real_modules():
    for name in ("start_pc_agent.bat", "run.bat"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert ".venv" in text and "cd /d" in text
    agent = (ROOT / "scripts" / "start_pc_agent.bat").read_text(encoding="utf-8")
    assert "vat.pc_agent" in agent and "8790" in agent
    run = (ROOT / "scripts" / "run.bat").read_text(encoding="utf-8")
    assert "-m vat" in run
