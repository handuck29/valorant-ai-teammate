"""Điểm vào của PC agent: `python -m vat.pc_agent`."""

from __future__ import annotations

import argparse
import secrets
import socket
import sys
from pathlib import Path

AGENT_VERSION = "1.1.0"


def _lan_ip() -> str:
    """IP nội bộ, để in ra hướng dẫn kết nối từ máy khác."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.2)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except Exception:
        return "127.0.0.1"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="May PC Agent — cổng điều khiển để trợ lý chạy test và sửa code trên máy này"
    )
    parser.add_argument("--root", default=".", help="thư mục dự án cho agent quản lý")
    parser.add_argument("--host", default="127.0.0.1", help="0.0.0.0 để mở trong LAN")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--token", default="", help="token bắt buộc; rỗng = tự sinh")
    parser.add_argument(
        "--allow-code",
        action="store_true",
        help="cho phép 'python -c' (nguy hiểm, chỉ bật khi thật sự cần)",
    )
    parser.add_argument(
        "--permission-minutes",
        type=float,
        default=15.0,
        help="thời hạn quyền điều khiển khi bật (phút, 0.5..120)",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        print(f"Không thấy thư mục: {root}", file=sys.stderr)
        return 2

    token = args.token.strip() or secrets.token_urlsafe(24)
    token_file = Path.cwd() / "agent_token.txt"
    try:
        token_file.write_text(token + "\n", encoding="utf-8")
    except OSError:
        token_file = None  # type: ignore[assignment]

    from vat.control.permission import ControlPermission
    from vat.pc_agent.server import create_agent_app
    from vat.util import logging as vat_logging

    vat_logging.setup("INFO")
    try:
        minutes = max(0.5, min(120.0, float(args.permission_minutes)))
    except (TypeError, ValueError):
        minutes = 15.0
    permission = ControlPermission(default_ttl_s=minutes * 60.0)
    app = create_agent_app(
        root, token, allow_code=args.allow_code, permission=permission
    )

    host_shown = "127.0.0.1" if args.host in ("0.0.0.0", "") else args.host
    print("=" * 62)
    print(f" May PC Agent {AGENT_VERSION}")
    print(f" Thư mục : {root}")
    print(f" Địa chỉ : http://{host_shown}:{args.port}")
    if args.host == "0.0.0.0":
        print(f" Trong LAN: http://{_lan_ip()}:{args.port}")
    print(f" Token   : {token}")
    if token_file:
        print(f" Đã lưu  : {token_file}")
    print(f" Quyền điều khiển: TẮT (tự tắt sau {minutes:g} phút khi bật)")
    print("=" * 62)
    print(" Giữ cửa sổ này mở. Ctrl+C để tắt.")
    print(" Bật quyền: dashboard May hoặc 'python scripts/pc_ctl.py permission on'.")
    print()

    import uvicorn

    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
