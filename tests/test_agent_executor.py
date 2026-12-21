import sys
import time
from pathlib import Path

from vat.pc_agent.executor import ProcessManager, run_command
from vat.pc_agent.security import UnsafeRequest
import pytest


def test_run_command_version(tmp_path):
    r = run_command([sys.executable, "-V"], root=tmp_path, timeout_s=30)
    assert r.returncode == 0
    assert "Python" in (r.stdout + r.stderr)


def test_run_command_captures_stdout_and_failure(tmp_path):
    script = tmp_path / "hello.py"
    script.write_text("import sys\nprint('xin chào')\nprint('lỗi', file=sys.stderr)\nsys.exit(3)\n")
    r = run_command([sys.executable, "hello.py"], root=tmp_path, timeout_s=30)
    assert r.returncode == 3
    assert "xin chào" in r.stdout
    assert "lỗi" in r.stderr


def test_run_command_rejects_bad_program(tmp_path):
    with pytest.raises(UnsafeRequest):
        run_command(["bash", "-c", "echo hi"], root=tmp_path)


def test_run_command_timeout(tmp_path):
    script = tmp_path / "slow.py"
    script.write_text("import time\ntime.sleep(10)\n")
    r = run_command([sys.executable, "slow.py"], root=tmp_path, timeout_s=1)
    assert r.timed_out is True
    assert r.returncode == -1


def test_run_command_python_path_allowed(tmp_path):
    # sys.executable may be a full path to python3.14 — validate by basename.
    r = run_command([sys.executable, "-V"], root=tmp_path, timeout_s=20)
    assert r.returncode == 0


def test_process_manager_start_logs_stop(tmp_path):
    script = tmp_path / "srv.py"
    script.write_text("import time\nprint('boot', flush=True)\ntime.sleep(30)\n")
    mgr = ProcessManager(tmp_path)
    try:
        r = mgr.start([sys.executable, "srv.py"], name="vat")
        assert r["started"] is True
        time.sleep(0.6)
        snap = mgr.status()["vat"]
        assert snap["running"] is True

        logs = mgr.logs("vat")
        for _ in range(20):
            if any("boot" in ln for ln in logs["lines"]):
                break
            time.sleep(0.1)
            logs = mgr.logs("vat")
        assert any("boot" in ln for ln in logs["lines"])

        # starting again returns existing
        r2 = mgr.start([sys.executable, "srv.py"], name="vat")
        assert r2["started"] is False

        stopped = mgr.stop("vat")
        assert stopped["stopped"] is True
        assert mgr.logs("vat")["running"] is False
    finally:
        mgr.stop_all()


def test_process_manager_logs_unknown_name(tmp_path):
    mgr = ProcessManager(tmp_path)
    assert mgr.logs("nope")["lines"] == []


def test_process_manager_rejects_bad_command(tmp_path):
    mgr = ProcessManager(tmp_path)
    with pytest.raises(UnsafeRequest):
        mgr.start(["nmap", "localhost"])


def test_process_manager_stop_missing(tmp_path):
    mgr = ProcessManager(tmp_path)
    assert mgr.stop("absent")["stopped"] is False
