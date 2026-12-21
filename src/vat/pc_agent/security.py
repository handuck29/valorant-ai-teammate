"""Kiểm tra an toàn cho PC agent: token, đường dẫn, lệnh được phép chạy."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

# Chỉ những chương trình này mới được chạy từ xa.
ALLOWED_PROGRAMS = {
    "python",
    "python3",
    "python.exe",
    "py",
    "py.exe",
    "pytest",
    "pytest.exe",
    "pip",
    "pip.exe",
    "pip3",
}

# Module được phép chạy bằng `python -m ...`
ALLOWED_MODULES = {
    "vat",
    "pytest",
    "pip",
    "uvicorn",
    "venv",
    "json.tool",
}

# Thư mục không cho ghi/xoá qua agent.
PROTECTED_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules"}

MAX_FILE_BYTES = 2_000_000
MAX_COMMAND_TIMEOUT_S = 600.0


class UnsafeRequest(Exception):
    """Yêu cầu bị từ chối vì lý do an toàn."""


def token_ok(supplied: str, expected: str) -> bool:
    """So sánh token theo kiểu chống dò thời gian."""
    if not expected:
        return False
    if not supplied:
        return False
    return secrets.compare_digest(supplied, expected)


def resolve_within(root: Path, rel: str) -> Path:
    """Đổi đường dẫn tương đối thành tuyệt đối, chặn thoát khỏi thư mục dự án."""
    root = Path(root).resolve()
    raw = (rel or ".").strip()
    if not raw:
        raw = "."
    if os.path.isabs(raw) or raw.startswith("~"):
        raise UnsafeRequest(f"Chỉ nhận đường dẫn tương đối: {rel}")
    candidate = (root / raw).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise UnsafeRequest(f"Đường dẫn ra ngoài thư mục dự án: {rel}") from exc
    return candidate


def _is_python(program: str) -> bool:
    base = Path(program).name.lower()
    return base.startswith("python") or base in ("py", "py.exe")


def _check_program(program: str) -> None:
    base = Path(program).name.lower()
    if base not in ALLOWED_PROGRAMS and not _is_python(base):
        raise UnsafeRequest(
            f"Không cho chạy '{program}'. Chỉ cho: python, pytest, pip."
        )


def validate_command(
    argv: list[str],
    *,
    root: Path,
    allow_code: bool = False,
) -> list[str]:
    """Chuẩn hoá và kiểm tra lệnh trước khi chạy (shell=False)."""
    if not isinstance(argv, list) or not argv:
        raise UnsafeRequest("Thiếu lệnh")
    if not all(isinstance(a, str) for a in argv):
        raise UnsafeRequest("Tham số lệnh phải là chuỗi")

    args = list(argv)
    program = args[0]
    _check_program(program)
    rest = args[1:]

    if _is_python(program):
        if rest and rest[0] in ("-c",):
            if not allow_code:
                raise UnsafeRequest(
                    "Chặn 'python -c' (chạy mã tuỳ ý). Bật allow_code nếu thật sự cần."
                )
        elif rest and rest[0] == "-m":
            if len(rest) < 2:
                raise UnsafeRequest("Thiếu tên module sau -m")
            if rest[1] not in ALLOWED_MODULES:
                raise UnsafeRequest(
                    f"Module '{rest[1]}' không nằm trong danh sách cho phép."
                )
        elif rest and rest[0].endswith(".py"):
            # Script phải nằm trong dự án.
            resolve_within(root, rest[0])
        elif rest and rest[0].startswith("-"):
            # -V, --version, -u … cho qua.
            pass
        else:
            raise UnsafeRequest(
                "Chỉ chạy 'python -m <module>', 'python <script.py>' hoặc 'python -V'."
            )

    for arg in rest:
        if "\x00" in arg:
            raise UnsafeRequest("Tham số chứa ký tự không hợp lệ")
    return args


def clamp_timeout(value: float | int | None, default: float = 120.0) -> float:
    try:
        t = float(value) if value is not None else default
    except (TypeError, ValueError):
        t = default
    return max(1.0, min(t, MAX_COMMAND_TIMEOUT_S))


def is_protected(root: Path, path: Path) -> bool:
    """Chặn ghi vào .git, .venv, __pycache__ …"""
    try:
        rel = path.resolve().relative_to(Path(root).resolve())
    except ValueError:
        return True
    return any(part in PROTECTED_DIRS for part in rel.parts)


def check_file_size(content: str) -> None:
    if len(content.encode("utf-8", errors="ignore")) > MAX_FILE_BYTES:
        raise UnsafeRequest(
            f"File quá lớn (> {MAX_FILE_BYTES // 1000} KB). Chia nhỏ rồi ghi lại."
        )
