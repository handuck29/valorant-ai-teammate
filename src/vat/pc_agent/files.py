"""Đọc/ghi file trong dự án, có kiểm tra an toàn."""

from __future__ import annotations

import base64
import shutil
from pathlib import Path
from typing import Any

from vat.pc_agent.security import (
    UnsafeRequest,
    check_file_size,
    is_protected,
    resolve_within,
)

TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".toml", ".json", ".yml", ".yaml", ".ini", ".cfg",
    ".html", ".css", ".js", ".ts", ".ps1", ".bat", ".cmd", ".env", ".example",
    ".gitignore", ".sql", ".log", ".jsonl",
}


def list_dir(root: Path, rel: str = ".", *, max_entries: int = 400) -> dict[str, Any]:
    path = resolve_within(root, rel)
    if not path.exists():
        raise UnsafeRequest(f"Không có thư mục: {rel}")
    if not path.is_dir():
        raise UnsafeRequest(f"Không phải thư mục: {rel}")

    entries = []
    for child in sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
        if child.name in ("__pycache__", ".pytest_cache"):
            continue
        try:
            stat = child.stat()
        except OSError:
            continue
        entries.append(
            {
                "name": child.name,
                "type": "dir" if child.is_dir() else "file",
                "size": stat.st_size if child.is_file() else None,
                "mtime": int(stat.st_mtime),
            }
        )
        if len(entries) >= max_entries:
            break
    return {"path": str(path.relative_to(Path(root).resolve())), "entries": entries}


def read_file(root: Path, rel: str, *, max_bytes: int = 400_000) -> dict[str, Any]:
    path = resolve_within(root, rel)
    if not path.is_file():
        raise UnsafeRequest(f"Không có file: {rel}")
    size = path.stat().st_size
    if size > max_bytes:
        data = path.read_bytes()[:max_bytes]
        return {
            "path": rel,
            "truncated": True,
            "size": size,
            "content_b64": base64.b64encode(data).decode("ascii"),
        }

    suffix = path.suffix.lower()
    is_text = suffix in TEXT_SUFFIXES or path.name in TEXT_SUFFIXES or _looks_text(path)
    if is_text:
        return {
            "path": rel,
            "truncated": False,
            "size": size,
            "content": path.read_text(encoding="utf-8", errors="replace"),
        }
    return {
        "path": rel,
        "truncated": False,
        "size": size,
        "content_b64": base64.b64encode(path.read_bytes()).decode("ascii"),
    }


def _looks_text(path: Path) -> bool:
    try:
        chunk = path.read_bytes()[:2048]
    except OSError:
        return False
    if b"\x00" in chunk:
        return False
    try:
        chunk.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def write_file(
    root: Path,
    rel: str,
    content: str,
    *,
    create_dirs: bool = True,
    backup: bool = True,
) -> dict[str, Any]:
    path = resolve_within(root, rel)
    if is_protected(root, path):
        raise UnsafeRequest(f"Không ghi vào vùng bảo vệ: {rel}")
    check_file_size(content)

    existed = path.exists()
    backup_path = None
    if existed and backup:
        backup_path = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(path, backup_path)

    if create_dirs:
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return {
        "path": rel,
        "bytes": len(content.encode("utf-8")),
        "created": not existed,
        "backup": str(backup_path.relative_to(Path(root).resolve()))
        if backup_path is not None
        else None,
    }


def apply_patch(root: Path, rel: str, old: str, new: str, *, replace_all: bool = False) -> dict[str, Any]:
    """Thay một đoạn text chính xác — an toàn hơn ghi đè cả file."""
    path = resolve_within(root, rel)
    if is_protected(root, path):
        raise UnsafeRequest(f"Không sửa vùng bảo vệ: {rel}")
    if not path.is_file():
        raise UnsafeRequest(f"Không có file: {rel}")

    original = path.read_text(encoding="utf-8")
    count = original.count(old)
    if count == 0:
        raise UnsafeRequest("Không tìm thấy đoạn cần thay trong file.")
    if count > 1 and not replace_all:
        raise UnsafeRequest(
            f"Đoạn cần thay xuất hiện {count} lần. Thêm ngữ cảnh hoặc dùng replace_all."
        )

    updated = original.replace(old, new) if replace_all else original.replace(old, new, 1)
    check_file_size(updated)
    shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    path.write_text(updated, encoding="utf-8", newline="\n")
    return {
        "path": rel,
        "replaced": count if replace_all else 1,
        "bytes_before": len(original.encode("utf-8")),
        "bytes_after": len(updated.encode("utf-8")),
    }


def delete_file(root: Path, rel: str) -> dict[str, Any]:
    path = resolve_within(root, rel)
    if is_protected(root, path):
        raise UnsafeRequest(f"Không xoá vùng bảo vệ: {rel}")
    if not path.exists():
        raise UnsafeRequest(f"Không có: {rel}")
    if path.is_dir():
        raise UnsafeRequest("Chỉ xoá file, không xoá thư mục.")
    path.unlink()
    return {"path": rel, "deleted": True}
