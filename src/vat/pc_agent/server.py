"""HTTP agent chạy trên PC người dùng: cho phép điều khiển, test, sửa từ xa.

Chỉ lắng nghe trên localhost theo mặc định. Muốn mở cho máy khác trong LAN thì
bật `--host 0.0.0.0` và token bắt buộc phải có.
"""

from __future__ import annotations

import json
import logging
import platform
import socket
import sys
import time
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from vat import __version__
from vat.control.permission import ControlPermission
from vat.pc_agent import files as file_ops
from vat.pc_agent.executor import ProcessManager, run_command, which_python
from vat.pc_agent.security import UnsafeRequest, resolve_within, token_ok

log = logging.getLogger("vat.agent")

AGENT_VERSION = "1.1.0"

# Các endpoint thay đổi máy (ghi/xoá/sửa file, chạy lệnh, bật app). Chỉ đọc
# (ls/read/status/logs) và dừng (stop/shutdown) vẫn dùng được khi quyền tắt —
# dừng là hành động an toàn, không bao giờ bị chặn.
GATED_PATHS = {
    "/api/write",
    "/api/patch",
    "/api/delete",
    "/api/run",
    "/api/start",
}


def _err(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "error": message}, status_code=status)


class AgentAuth(BaseHTTPMiddleware):
    """Mọi request (trừ /health) phải kèm token; thao tác ghi cần quyền bật."""

    async def dispatch(self, request: Request, call_next):
        state = request.app.state.agent
        if request.url.path == "/health":
            return await call_next(request)
        supplied = request.headers.get("x-agent-token", "")
        if not token_ok(supplied, state["token"]):
            return _err("Sai hoặc thiếu token agent", 401)
        if (
            request.method == "POST"
            and request.url.path in GATED_PATHS
            and not state["permission"].snapshot().enabled
        ):
            return _err(
                "Quyền điều khiển máy đang tắt. Bật trong dashboard May "
                "(hoặc 'pc_ctl.py permission on') trước khi thao tác.",
                403,
            )
        return await call_next(request)


def create_agent_app(
    root: Path,
    token: str,
    *,
    allow_code: bool = False,
    permission: ControlPermission | None = None,
) -> Starlette:
    root = Path(root).resolve()
    manager = ProcessManager(root)
    permission = permission or ControlPermission()

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "ok": True,
                "agent": AGENT_VERSION,
                "app": __version__,
                "host": socket.gethostname(),
                "platform": platform.platform(),
                "python": sys.version.split()[0],
                "root": str(root),
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )

    async def status(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "ok": True,
                "root": str(root),
                "python": which_python(),
                "processes": manager.status(),
                "has_config": (root / "config.toml").exists(),
                "has_venv": (root / ".venv").exists(),
                "control": permission.snapshot().to_dict(),
            }
        )

    async def permission_api(request: Request) -> JSONResponse:
        if request.method == "GET":
            return JSONResponse({"ok": True, "control": permission.snapshot().to_dict()})
        body = await _json(request)
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            return _err("Cần 'enabled' là true hoặc false")
        ttl = body.get("ttl_s")
        if ttl is not None:
            if isinstance(ttl, bool) or not isinstance(ttl, (int, float)):
                return _err("'ttl_s' phải là số giây")
            if ttl != ttl or ttl <= 0:  # NaN / <= 0
                return _err("'ttl_s' phải lớn hơn 0")
        try:
            snap = permission.set(
                enabled,
                reason="Bật qua token PC Agent" if enabled else "Tắt qua token PC Agent",
                ttl_s=ttl,
            )
        except (TypeError, ValueError) as exc:
            return _err(f"Giá trị không hợp lệ: {exc}")
        return JSONResponse({"ok": True, "control": snap.to_dict()})

    async def ls(request: Request) -> JSONResponse:
        rel = request.query_params.get("path", ".")
        return JSONResponse({"ok": True, **file_ops.list_dir(root, rel)})

    async def read(request: Request) -> JSONResponse:
        rel = request.query_params.get("path", "")
        if not rel:
            return _err("Thiếu ?path=")
        return JSONResponse({"ok": True, **file_ops.read_file(root, rel)})

    async def write(request: Request) -> JSONResponse:
        body = await _json(request)
        rel = str(body.get("path", "")).strip()
        content = body.get("content")
        if not rel or not isinstance(content, str):
            return _err("Cần 'path' và 'content' (chuỗi)")
        return JSONResponse(
            {"ok": True, **file_ops.write_file(root, rel, content, backup=bool(body.get("backup", True)))}
        )

    async def patch(request: Request) -> JSONResponse:
        body = await _json(request)
        rel = str(body.get("path", "")).strip()
        old = body.get("old")
        new = body.get("new")
        if not rel or not isinstance(old, str) or not isinstance(new, str):
            return _err("Cần 'path', 'old', 'new' (chuỗi)")
        return JSONResponse(
            {
                "ok": True,
                **file_ops.apply_patch(
                    root, rel, old, new, replace_all=bool(body.get("replace_all", False))
                ),
            }
        )

    async def delete(request: Request) -> JSONResponse:
        body = await _json(request)
        rel = str(body.get("path", "")).strip()
        if not rel:
            return _err("Cần 'path'")
        return JSONResponse({"ok": True, **file_ops.delete_file(root, rel)})

    async def run(request: Request) -> JSONResponse:
        body = await _json(request)
        argv = body.get("argv")
        if not isinstance(argv, list):
            return _err("Cần 'argv' là mảng, ví dụ [\"python\",\"-m\",\"pytest\",\"-q\"]")
        result = run_command(
            [str(a) for a in argv],
            root=root,
            timeout_s=body.get("timeout_s", 120),
            allow_code=allow_code and bool(body.get("allow_code", False)),
        )
        return JSONResponse({"ok": result.returncode == 0, **result.to_dict()})

    async def start(request: Request) -> JSONResponse:
        body = await _json(request)
        argv = body.get("argv") or [which_python(), "-m", "vat"]
        if not isinstance(argv, list):
            return _err("Cần 'argv' là mảng")
        argv = [str(a) for a in argv]
        if argv and argv[0].startswith("-"):
            # `start -- -m vat` (or "python -m vat") — a bare flag list means
            # "run this with the same interpreter as the agent".
            argv = [which_python(), *argv]
        name = str(body.get("name", "vat"))
        env_extra = body.get("env") if isinstance(body.get("env"), dict) else None
        try:
            return JSONResponse(
                {"ok": True, **manager.start([str(a) for a in argv], name=name, env_extra=env_extra)}
            )
        except UnsafeRequest as exc:
            return _err(str(exc))

    async def stop(request: Request) -> JSONResponse:
        body = await _json(request)
        name = str(body.get("name", "vat"))
        return JSONResponse({"ok": True, **manager.stop(name)})

    async def logs(request: Request) -> JSONResponse:
        name = request.query_params.get("name", "vat")
        tail = int(request.query_params.get("tail", "200") or 200)
        return JSONResponse({"ok": True, **manager.logs(name, tail=tail)})

    async def shutdown(_request: Request) -> JSONResponse:
        manager.stop_all()
        import threading

        threading.Timer(0.4, lambda: __import__("os")._exit(0)).start()
        return JSONResponse({"ok": True, "bye": True})

    async def index(_request: Request) -> HTMLResponse:
        return HTMLResponse(_AGENT_PAGE)

    routes = [
        Route("/", index),
        Route("/health", health),
        Route("/api/status", status),
        Route("/api/permission", permission_api, methods=["GET", "POST"]),
        Route("/api/ls", ls),
        Route("/api/read", read),
        Route("/api/write", write, methods=["POST"]),
        Route("/api/patch", patch, methods=["POST"]),
        Route("/api/delete", delete, methods=["POST"]),
        Route("/api/run", run, methods=["POST"]),
        Route("/api/start", start, methods=["POST"]),
        Route("/api/stop", stop, methods=["POST"]),
        Route("/api/logs", logs),
        Route("/api/shutdown", shutdown, methods=["POST"]),
    ]
    app = Starlette(routes=routes, exception_handlers={UnsafeRequest: _on_unsafe})
    app.state.agent = {
        "root": root,
        "token": token,
        "manager": manager,
        "permission": permission,
    }
    app.add_middleware(AgentAuth)
    return app


def _on_unsafe(_request: Request, exc: UnsafeRequest) -> JSONResponse:
    """Mọi yêu cầu bị từ chối vì an toàn trả về 400 kèm lý do."""
    return _err(str(exc), 400)


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


_AGENT_PAGE = """<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><title>May PC Agent</title>
<style>body{background:#0f1115;color:#e8ecf3;font:14px/1.5 system-ui,sans-serif;padding:24px;max-width:820px;margin:auto}
code,pre{background:#171a21;border:1px solid #262b36;border-radius:8px;padding:2px 6px}
pre{padding:12px;overflow:auto}h1{font-size:18px}.ok{color:#3ddc97}.warn{color:#ffb454}</style></head>
<body><h1>May — PC Agent đang chạy</h1>
<p class="ok">Agent sẵn sàng. Đây là cổng để trợ lý kết nối, chạy test và sửa code trên máy này.</p>
<p>Mọi thao tác cần header <code>x-agent-token</code>. Xem token trong file <code>agent_token.txt</code>
cạnh script chạy, hoặc trong console lúc khởi động.</p>
<p class="warn">Quyền điều khiển máy mặc định TẮT. Bật trong dashboard May (công tắc “Cho May điều khiển máy”)
hoặc bằng <code>pc_ctl.py permission on</code>; quyền tự tắt sau vài phút. Khi tắt vẫn xem được
status/ls/read/logs và dừng được (stop/shutdown); ghi/xoá/sửa file, chạy lệnh và bật app cần quyền bật.</p>
<pre>curl -H "x-agent-token: TOKEN" http://127.0.0.1:8790/health</pre>
<p class="warn">Đóng cửa sổ console hoặc bấm Ctrl+C để tắt agent.</p>
</body></html>
"""
