#!/usr/bin/env python3
"""Công cụ điều khiển PC agent từ máy khác.

Ví dụ:
    python scripts/pc_ctl.py --url http://<ip-pc>:8790 --token <token> health
    python scripts/pc_ctl.py status
    python scripts/pc_ctl.py ls src/vat
    python scripts/pc_ctl.py read src/vat/config.py
    python scripts/pc_ctl.py run python -m pytest -q
    python scripts/pc_ctl.py start
    python scripts/pc_ctl.py logs --tail 50
    python scripts/pc_ctl.py stop
    python scripts/pc_ctl.py permission status
    python scripts/pc_ctl.py permission on --minutes 15
    python scripts/pc_ctl.py permission off

Token được lấy theo thứ tự: --token, biến môi trường VAT_AGENT_TOKEN,
file agent_token.txt (ở thư mục hiện tại hoặc cạnh script).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

DEFAULT_URL = "http://127.0.0.1:8790"


class AgentError(Exception):
    """Agent từ chối hoặc không liên lạc được."""


class AgentClient:
    def __init__(
        self,
        base_url: str = DEFAULT_URL,
        token: str = "",
        *,
        client: httpx.Client | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._client = client or httpx.Client(timeout=timeout_s)

    def _headers(self) -> dict[str, str]:
        return {"x-agent-token": self.token}

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict | None = None,
        params: dict | None = None,
    ) -> dict[str, Any]:
        try:
            resp = self._client.request(
                method,
                f"{self.base_url}{path}",
                headers=self._headers(),
                json=json_body,
                params=params,
            )
        except httpx.HTTPError as exc:
            raise AgentError(
                f"Không kết nối được agent tại {self.base_url}: {exc}"
            ) from exc
        try:
            data = resp.json()
        except Exception as exc:
            raise AgentError(
                f"Agent trả về không phải JSON (HTTP {resp.status_code})"
            ) from exc
        if resp.status_code >= 400 or data.get("ok") is False and "returncode" not in data:
            msg = data.get("error") or f"HTTP {resp.status_code}"
            if "stderr" in data and data.get("stderr"):
                msg += f"\n{data['stderr']}"
            raise AgentError(str(msg))
        return data

    def health(self) -> dict[str, Any]:
        return self.request("GET", "/health")

    def status(self) -> dict[str, Any]:
        return self.request("GET", "/api/status")

    def ls(self, path: str = ".") -> dict[str, Any]:
        return self.request("GET", "/api/ls", params={"path": path})

    def read(self, path: str) -> dict[str, Any]:
        return self.request("GET", "/api/read", params={"path": path})

    def write(self, path: str, content: str, *, backup: bool = True) -> dict[str, Any]:
        return self.request(
            "POST", "/api/write", json_body={"path": path, "content": content, "backup": backup}
        )

    def patch(
        self, path: str, old: str, new: str, *, replace_all: bool = False
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            "/api/patch",
            json_body={"path": path, "old": old, "new": new, "replace_all": replace_all},
        )

    def delete(self, path: str) -> dict[str, Any]:
        return self.request("POST", "/api/delete", json_body={"path": path})

    def run(self, argv: list[str], *, timeout_s: float = 120.0) -> dict[str, Any]:
        return self.request(
            "POST", "/api/run", json_body={"argv": argv, "timeout_s": timeout_s}
        )

    def start(
        self,
        argv: list[str] | None = None,
        *,
        name: str = "vat",
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"name": name}
        if argv is not None:
            body["argv"] = argv
        if env:
            body["env"] = env
        return self.request("POST", "/api/start", json_body=body)

    def stop(self, name: str = "vat") -> dict[str, Any]:
        return self.request("POST", "/api/stop", json_body={"name": name})

    def logs(self, name: str = "vat", *, tail: int = 200) -> dict[str, Any]:
        return self.request("GET", "/api/logs", params={"name": name, "tail": tail})

    def permission(self, action: str = "status", *, minutes: float = 0.0) -> dict[str, Any]:
        action = (action or "status").lower()
        if action == "status":
            return self.request("GET", "/api/permission")
        body: dict[str, Any] = {"enabled": action == "on"}
        if action == "on" and minutes > 0:
            body["ttl_s"] = float(minutes) * 60.0
        return self.request("POST", "/api/permission", json_body=body)


def find_token(explicit: str = "") -> str:
    if explicit:
        return explicit
    env = os.environ.get("VAT_AGENT_TOKEN", "").strip()
    if env:
        return env
    here = Path(__file__).resolve().parent
    candidates = [
        Path.cwd() / "agent_token.txt",
        here / "agent_token.txt",
        here.parent / "agent_token.txt",
    ]
    for path in candidates:
        if path.is_file():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text.split()[0]
    return ""


def _print(data: dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Điều khiển May PC Agent từ xa")
    parser.add_argument("--url", default=os.environ.get("VAT_AGENT_URL", DEFAULT_URL))
    parser.add_argument("--token", default="")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("health")
    sub.add_parser("status")
    sub.add_parser("shutdown")

    p_ls = sub.add_parser("ls")
    p_ls.add_argument("path", nargs="?", default=".")

    p_read = sub.add_parser("read")
    p_read.add_argument("path")

    p_write = sub.add_parser("write")
    p_write.add_argument("path")
    p_write.add_argument("--content", required=True)
    p_write.add_argument("--no-backup", action="store_true")

    p_patch = sub.add_parser("patch")
    p_patch.add_argument("path")
    p_patch.add_argument("--old", required=True)
    p_patch.add_argument("--new", required=True)
    p_patch.add_argument("--all", action="store_true")

    p_del = sub.add_parser("delete")
    p_del.add_argument("path")

    p_run = sub.add_parser("run")
    p_run.add_argument("--timeout", type=float, default=120.0)
    # dest="argv": "cmd" is the sub-command name set by add_subparsers; a positional
    # also called "cmd" would overwrite it and the dispatch below would never match.
    p_run.add_argument("argv", nargs=argparse.REMAINDER, help="lệnh cần chạy (sau --)")

    p_start = sub.add_parser("start")
    p_start.add_argument("--name", default="vat")
    p_start.add_argument("argv", nargs=argparse.REMAINDER, help="lệnh khởi động (mặc định -m vat)")

    p_stop = sub.add_parser("stop")
    p_stop.add_argument("--name", default="vat")

    p_logs = sub.add_parser("logs")
    p_logs.add_argument("--name", default="vat")
    p_logs.add_argument("--tail", type=int, default=200)

    p_perm = sub.add_parser("permission", help="xem/bật/tắt quyền điều khiển máy (mặc định tắt)")
    p_perm.add_argument("action", nargs="?", default="status", choices=["status", "on", "off"])
    p_perm.add_argument("--minutes", type=float, default=0.0, help="thời hạn khi bật (phút, 0.5..120)")

    args = parser.parse_args(argv)
    token = find_token(args.token)
    client = AgentClient(args.url, token)

    try:
        if args.cmd == "health":
            _print(client.health())
        elif args.cmd == "status":
            _print(client.status())
        elif args.cmd == "shutdown":
            _print(client.request("POST", "/api/shutdown", json_body={}))
        elif args.cmd == "ls":
            data = client.ls(args.path)
            for e in data.get("entries", []):
                print(f"{e['type']:4} {e['name']}" + (f"  ({e['size']} B)" if e["size"] is not None else ""))
        elif args.cmd == "read":
            data = client.read(args.path)
            if "content" in data:
                sys.stdout.write(data["content"])
                if not data["content"].endswith("\n"):
                    sys.stdout.write("\n")
            else:
                print(data.get("content_b64", ""))
        elif args.cmd == "write":
            _print(client.write(args.path, args.content, backup=not args.no_backup))
        elif args.cmd == "patch":
            _print(client.patch(args.path, args.old, args.new, replace_all=args.all))
        elif args.cmd == "delete":
            _print(client.delete(args.path))
        elif args.cmd == "run":
            cmd = list(args.argv)
            if cmd and cmd[0] == "--":
                cmd = cmd[1:]
            data = client.run(cmd, timeout_s=args.timeout)
            sys.stdout.write(data.get("stdout", ""))
            sys.stderr.write(data.get("stderr", ""))
            print(json.dumps({k: data[k] for k in ("ok", "returncode", "duration_s", "timed_out")}, ensure_ascii=False))
            return 0 if data.get("ok") else 1
        elif args.cmd == "start":
            cmd = list(args.argv)
            if cmd and cmd[0] == "--":
                cmd = cmd[1:]
            _print(client.start(cmd or None, name=args.name))
        elif args.cmd == "stop":
            _print(client.stop(args.name))
        elif args.cmd == "logs":
            data = client.logs(args.name, tail=args.tail)
            for line in data.get("lines", []):
                print(line)
            print(json.dumps({"running": data.get("running"), "pid": data.get("pid")}, ensure_ascii=False), file=sys.stderr)
        elif args.cmd == "permission":
            _print(client.permission(args.action, minutes=args.minutes))
    except AgentError as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
