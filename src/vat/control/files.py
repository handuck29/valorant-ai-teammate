"""Thao tác file an toàn trong một thư mục workspace cố định.

Chỉ đọc/ghi file văn bản nhỏ với phần mở rộng cho phép, không xoá, không đi
ra ngoài workspace: chặn đường dẫn tuyệt đối, `..`, tên ẩn/tên Windows cấm và
symlink trỏ ra ngoài. Mọi nội dung đọc được đều được cắt ngắn trước khi đưa
vào lịch sử/chi tiết bước để không làm phình prompt hay audit.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

WORKSPACE_DIRNAME = "workspace"
ALLOWED_EXTENSIONS = (".txt", ".md", ".json", ".csv", ".toml", ".ini", ".log")


def default_workspace_dir() -> Path:
    """Fixed workspace root: `<app_dir>/workspace` (next to config/exe)."""
    from vat.paths import app_dir

    return app_dir() / WORKSPACE_DIRNAME


MAX_PATH_CHARS = 120
MAX_CONTENT_CHARS = 4000
MAX_FILE_BYTES = 100 * 1024
MAX_READ_RESULT_CHARS = 2000
MAX_LIST_ENTRIES = 100
MAX_LIST_CHARS = 4000

_WINDOWS_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *[f"com{i}" for i in range(1, 10)],
    *[f"lpt{i}" for i in range(1, 10)],
}
_INVALID_CHARS = set('<>:"|?*')
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class WorkspaceError(ValueError):
    """Đường dẫn hoặc nội dung file không hợp lệ/không an toàn."""


def _validate_segment(seg: str) -> None:
    if not seg:
        raise WorkspaceError("Đường dẫn không hợp lệ.")
    if seg in (".", ".."):
        raise WorkspaceError("Không được dùng '.' hoặc '..' trong đường dẫn.")
    if seg.startswith("."):
        raise WorkspaceError(
            "Không được dùng tên file/thư mục ẩn (bắt đầu bằng '.')."
        )
    if seg != seg.strip() or seg.endswith("."):
        raise WorkspaceError("Tên file/thư mục không được có khoảng trắng/dấu chấm ở cuối.")
    if any(ch in _INVALID_CHARS or ord(ch) < 32 or ord(ch) == 127 for ch in seg):
        raise WorkspaceError("Tên file/thư mục chứa ký tự không hợp lệ.")
    stem = seg.split(".", 1)[0].strip().lower()
    if stem in _WINDOWS_RESERVED:
        raise WorkspaceError(
            f"Tên '{seg}' là tên dành riêng của Windows, không được dùng."
        )


def validate_relative_path(value: Any, *, require_extension: bool = True) -> str:
    """Validate a relative workspace file path and return a canonical form."""
    if not isinstance(value, str):
        raise WorkspaceError("'path' phải là chuỗi.")
    raw = value.strip()
    if not raw:
        raise WorkspaceError("Thiếu 'path'.")
    if len(raw) > MAX_PATH_CHARS:
        raise WorkspaceError(
            f"Đường dẫn quá dài (tối đa {MAX_PATH_CHARS} ký tự)."
        )
    if _CONTROL_RE.search(raw):
        raise WorkspaceError("Đường dẫn chứa ký tự không hợp lệ.")
    if raw.startswith(("/", "\\")) or _DRIVE_RE.match(raw):
        raise WorkspaceError("Chỉ dùng đường dẫn tương đối trong thư mục workspace.")
    normalized = raw.replace("\\", "/")
    if normalized.endswith("/"):
        raise WorkspaceError("Đường dẫn file không được kết thúc bằng '/'.")
    parts = normalized.split("/")
    if any(not part for part in parts):
        raise WorkspaceError("Đường dẫn không hợp lệ.")
    for seg in parts:
        _validate_segment(seg)
    if require_extension:
        last = parts[-1]
        suffix = Path(last).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise WorkspaceError(
                "Chỉ đọc/ghi được file văn bản: " + ", ".join(ALLOWED_EXTENSIONS) + "."
            )
        if not last[: -len(suffix)].strip():
            raise WorkspaceError("Tên file không được để trống trước phần mở rộng.")
    return "/".join(parts)


def validate_dir_path(value: Any) -> str:
    """Validate an optional relative sub-directory path (empty = workspace root)."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise WorkspaceError("'path' phải là chuỗi.")
    raw = value.strip()
    if raw in ("", ".", "./", ".\\"):
        return ""
    if len(raw) > MAX_PATH_CHARS:
        raise WorkspaceError(
            f"Đường dẫn quá dài (tối đa {MAX_PATH_CHARS} ký tự)."
        )
    if _CONTROL_RE.search(raw):
        raise WorkspaceError("Đường dẫn chứa ký tự không hợp lệ.")
    if raw.startswith(("/", "\\")) or _DRIVE_RE.match(raw):
        raise WorkspaceError("Chỉ dùng đường dẫn tương đối trong thư mục workspace.")
    normalized = raw.replace("\\", "/")
    while normalized.endswith("/"):
        normalized = normalized[:-1]
    if not normalized:
        raise WorkspaceError("Đường dẫn không hợp lệ.")
    parts = normalized.split("/")
    if any(not part for part in parts):
        raise WorkspaceError("Đường dẫn không hợp lệ.")
    for seg in parts:
        _validate_segment(seg)
    return "/".join(parts)


def validate_content(value: Any) -> str:
    """Validate file text content (may be empty; never NUL bytes)."""
    if not isinstance(value, str):
        raise WorkspaceError("'content' phải là chuỗi.")
    if len(value) > MAX_CONTENT_CHARS:
        raise WorkspaceError(
            f"'content' quá dài (tối đa {MAX_CONTENT_CHARS} ký tự)."
        )
    if "\x00" in value:
        raise WorkspaceError("'content' chứa ký tự không hợp lệ.")
    return value


def clip_text(text: str, limit: int = MAX_READ_RESULT_CHARS) -> str:
    """Truncate text to at most `limit` characters (with an ellipsis)."""
    value = str(text or "")
    if limit <= 0:
        return ""
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


class WorkspaceFiles:
    """Read/write small text files under a single fixed root directory."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _root(self) -> Path:
        return self.root.resolve()

    def _resolve(self, rel: str) -> Path:
        root = self._root()
        candidate = (root / rel).resolve()
        if candidate == root or not candidate.is_relative_to(root):
            raise WorkspaceError("Đường dẫn ra ngoài thư mục workspace.")
        return candidate

    def write_file(self, path: Any, content: Any) -> str:
        rel = validate_relative_path(path)
        text = validate_content(content)
        target = self._resolve(rel)
        data = text.encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            raise WorkspaceError("File quá lớn để ghi vào workspace.")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.is_dir():
                raise WorkspaceError(f"'{rel}' là thư mục, không phải file.")
            target.write_bytes(data)
        except WorkspaceError:
            raise
        except OSError as exc:
            raise WorkspaceError(f"Không ghi được file '{rel}': {exc}") from exc
        return f"Đã ghi {len(text)} ký tự vào {rel}"

    def append_file(self, path: Any, content: Any) -> str:
        rel = validate_relative_path(path)
        text = validate_content(content)
        target = self._resolve(rel)
        data = text.encode("utf-8")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.is_dir():
                raise WorkspaceError(f"'{rel}' là thư mục, không phải file.")
            current = target.stat().st_size if target.exists() else 0
            if current + len(data) > MAX_FILE_BYTES:
                raise WorkspaceError(
                    "File sau khi thêm sẽ quá lớn (tối đa 100 KB trong workspace)."
                )
            with target.open("ab") as fh:
                fh.write(data)
        except WorkspaceError:
            raise
        except OSError as exc:
            raise WorkspaceError(f"Không ghi được file '{rel}': {exc}") from exc
        return f"Đã thêm {len(text)} ký tự vào {rel}"

    def read_file(self, path: Any) -> str:
        rel = validate_relative_path(path)
        target = self._resolve(rel)
        try:
            if target.is_dir():
                raise WorkspaceError(f"'{rel}' là thư mục, không phải file.")
            size = target.stat().st_size
        except WorkspaceError:
            raise
        except FileNotFoundError as exc:
            raise WorkspaceError(f"Không tìm thấy file '{rel}' trong workspace.") from exc
        except OSError as exc:
            raise WorkspaceError(f"Không đọc được file '{rel}': {exc}") from exc
        if size > MAX_FILE_BYTES:
            raise WorkspaceError(
                f"File '{rel}' quá lớn để đọc (tối đa {MAX_FILE_BYTES // 1024} KB)."
            )
        try:
            data = target.read_bytes()
        except OSError as exc:
            raise WorkspaceError(f"Không đọc được file '{rel}': {exc}") from exc
        return data.decode("utf-8", errors="replace")

    def list_files(self, path: Any = "") -> str:
        rel = validate_dir_path(path)
        root = self._root()
        try:
            target = root if not rel else (root / rel).resolve()
            if not target.is_relative_to(root):
                raise WorkspaceError("Đường dẫn ra ngoài thư mục workspace.")
            if not target.exists():
                if not rel:
                    return "Workspace trống — chưa có file nào."
                raise WorkspaceError(f"Không tìm thấy thư mục '{rel}' trong workspace.")
            if not target.is_dir():
                raise WorkspaceError(f"'{rel}' không phải thư mục.")
            children = sorted(
                target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())
            )
        except WorkspaceError:
            raise
        except OSError as exc:
            raise WorkspaceError(f"Không xem được thư mục workspace: {exc}") from exc

        lines: list[str] = []
        for child in children:
            name = child.name
            if name.startswith("."):
                continue
            try:
                resolved = child.resolve()
                if not resolved.is_relative_to(root):
                    continue
                is_dir = child.is_dir()
                if is_dir:
                    lines.append(f"{name}/")
                elif Path(name).suffix.lower() in ALLOWED_EXTENSIONS:
                    lines.append(f"{name} ({child.stat().st_size} bytes)")
            except OSError:
                continue
            if len(lines) >= MAX_LIST_ENTRIES:
                lines.append("… (còn nữa)")
                break

        label = rel or WORKSPACE_DIRNAME
        body = f"{label}/ — {len(lines)} mục:\n" + "\n".join(lines) if lines else (
            f"{label}/ trống."
        )
        return clip_text(body, MAX_LIST_CHARS)
