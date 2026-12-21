import sys
import time

import pytest
from starlette.testclient import TestClient

from vat.pc_agent.server import create_agent_app


@pytest.fixture
def agent(tmp_path):
    (tmp_path / "hello.txt").write_text("xin chào", encoding="utf-8")
    app = create_agent_app(tmp_path, "tok-123")
    return TestClient(app), tmp_path


HEADERS = {"x-agent-token": "tok-123"}


def test_health_needs_no_token(tmp_path):
    client = TestClient(create_agent_app(tmp_path, "tok"))
    body = client.get("/health").json()
    assert body["ok"] is True
    assert body["root"] == str(tmp_path.resolve())


def test_api_requires_token(agent):
    client, _ = agent
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"x-agent-token": "sai"}).status_code == 401
    assert client.get("/api/status", headers=HEADERS).status_code == 200


def test_status_shape(agent):
    client, _ = agent
    body = client.get("/api/status", headers=HEADERS).json()
    assert body["has_config"] is False
    assert body["processes"] == {}


def test_ls_and_read(agent):
    client, root = agent
    names = [e["name"] for e in client.get("/api/ls", headers=HEADERS).json()["entries"]]
    assert "hello.txt" in names
    body = client.get("/api/read", headers=HEADERS, params={"path": "hello.txt"}).json()
    assert body["content"] == "xin chào"


def test_read_without_path(agent):
    client, _ = agent
    r = client.get("/api/read", headers=HEADERS)
    assert r.status_code == 400


def test_write_and_patch(agent):
    client, _ = agent
    r = client.post(
        "/api/write", headers=HEADERS, json={"path": "sub/x.py", "content": "a = 1\n"}
    )
    assert r.json()["ok"] is True
    r = client.post(
        "/api/patch",
        headers=HEADERS,
        json={"path": "sub/x.py", "old": "a = 1", "new": "a = 2"},
    )
    assert r.json()["ok"] is True
    out = client.get("/api/read", headers=HEADERS, params={"path": "sub/x.py"}).json()
    assert out["content"] == "a = 2\n"


def test_write_requires_content(agent):
    client, _ = agent
    r = client.post("/api/write", headers=HEADERS, json={"path": "x.py"})
    assert r.status_code == 400


def test_patch_reports_unsafe_as_400(agent):
    client, _ = agent
    r = client.post(
        "/api/patch", headers=HEADERS, json={"path": "hello.txt", "old": "zzz", "new": "y"}
    )
    assert r.status_code == 400
    assert r.json()["ok"] is False


def test_escape_attempt_is_400(agent):
    client, _ = agent
    r = client.get("/api/read", headers=HEADERS, params={"path": "../../etc/passwd"})
    assert r.status_code == 400


def test_delete(agent):
    client, root = agent
    r = client.post("/api/delete", headers=HEADERS, json={"path": "hello.txt"})
    assert r.json()["deleted"] is True
    assert not (root / "hello.txt").exists()


def test_run_command(agent):
    client, _ = agent
    r = client.post(
        "/api/run",
        headers=HEADERS,
        json={"argv": [sys.executable, "-V"], "timeout_s": 20},
    )
    body = r.json()
    assert body["ok"] is True
    assert "Python" in (body["stdout"] + body["stderr"])


def test_run_requires_argv_list(agent):
    client, _ = agent
    assert client.post("/api/run", headers=HEADERS, json={"argv": "ls"}).status_code == 400


def test_run_blocks_bad_program(agent):
    client, _ = agent
    r = client.post(
        "/api/run", headers=HEADERS, json={"argv": ["curl", "http://x"], "timeout_s": 5}
    )
    assert r.status_code == 400


def test_run_failure_marks_ok_false(agent):
    client, root = agent
    (root / "fail.py").write_text("import sys\nsys.exit(2)\n")
    body = client.post(
        "/api/run", headers=HEADERS, json={"argv": [sys.executable, "fail.py"], "timeout_s": 20}
    ).json()
    assert body["ok"] is False and body["returncode"] == 2


def test_start_logs_stop(agent):
    client, root = agent
    (root / "srv.py").write_text("import time\nprint('hello-agent', flush=True)\ntime.sleep(30)\n")
    started = client.post(
        "/api/start", headers=HEADERS, json={"argv": [sys.executable, "srv.py"], "name": "vat"}
    ).json()
    assert started["started"] is True
    lines = []
    for _ in range(30):
        lines = client.get("/api/logs", headers=HEADERS, params={"name": "vat"}).json()["lines"]
        if any("hello-agent" in ln for ln in lines):
            break
        time.sleep(0.1)
    assert any("hello-agent" in ln for ln in lines)

    stopped = client.post("/api/stop", headers=HEADERS, json={"name": "vat"}).json()
    assert stopped["stopped"] is True


def test_start_prepends_interpreter_when_only_flags_given(agent):
    """`start -- -m vat` is the documented call; it must not be rejected."""
    client, root = agent
    (root / "srv.py").write_text("import time\nprint('flag-agent', flush=True)\ntime.sleep(30)\n")
    started = client.post(
        "/api/start", headers=HEADERS, json={"argv": ["-m", "pytest", "--version"], "name": "flg"}
    ).json()
    assert started["started"] is True
    assert started["argv"][0] == sys.executable
    client.post("/api/stop", headers=HEADERS, json={"name": "flg"})


def test_start_rejects_shell_like_program(agent):
    client, _ = agent
    r = client.post(
        "/api/start", headers=HEADERS, json={"argv": ["rm", "-rf", "/"], "name": "x"}
    )
    assert r.status_code == 400


def test_index_page_lists_no_token(agent):
    client, _ = agent
    client.cookies.set("x", "y")
    # Index is behind auth too (only /health is public); with header it works.
    r = client.get("/", headers=HEADERS)
    assert r.status_code == 200 and "PC Agent" in r.text
