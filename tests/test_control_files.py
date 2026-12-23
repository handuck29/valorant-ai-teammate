"""v0.5.0: thao tác file an toàn trong workspace + app mở rộng."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from vat.control.desktop import _known_app_paths
from vat.control.files import (
    ALLOWED_EXTENSIONS,
    MAX_CONTENT_CHARS,
    MAX_LIST_ENTRIES,
    MAX_PATH_CHARS,
    MAX_READ_RESULT_CHARS,
    WorkspaceError,
    WorkspaceFiles,
    clip_text,
    default_workspace_dir,
    validate_content,
    validate_dir_path,
    validate_relative_path,
)


def _write(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# Path / content validation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        None,
        123,
        "/etc/passwd.txt",
        "\\Windows\\win.ini",
        "C:\\Windows\\x.txt",
        "c:/temp/x.txt",
        "\\\\server\\share\\x.txt",
        "../escape.txt",
        "..\\escape.txt",
        "a/../../b.txt",
        "a/../b.txt",
        "./a.txt",
        "a/./b.txt",
        ".hidden.txt",
        "dir/.hidden/a.txt",
        "a.txt/",
        "a//b.txt",
        "a./b.txt",
        "a /b.txt",
        "a<b.txt",
        "a?.txt",
        "a*.txt",
        "a|b.txt",
        'a"b.txt',
        "a\x00b.txt",
        "a\nb.txt",
        "CON.txt",
        "con.md",
        "PRN.txt",
        "aux.json",
        "nul.txt",
        "COM1.txt",
        "lpt9.txt",
        "sub/NUL.txt",
        "note",
        "script.exe",
        "run.bat",
        ".env",
        "secret.env",
        "a.txt.exe",
        ".txt",
        "x" * (MAX_PATH_CHARS + 1) + ".txt",
        "sub/" + "a" * MAX_PATH_CHARS + ".txt",
    ],
)
def test_validate_relative_path_rejects_unsafe_or_bad(value):
    with pytest.raises(WorkspaceError):
        validate_relative_path(value)


def test_validate_relative_path_accepts_and_normalizes():
    assert validate_relative_path("note.txt") == "note.txt"
    assert validate_relative_path("  sub\\note.MD  ") == "sub/note.MD"
    assert validate_relative_path("a/b/c.json") == "a/b/c.json"
    for ext in ALLOWED_EXTENSIONS:
        assert validate_relative_path(f"file{ext}") == f"file{ext}"
    assert validate_relative_path("x" * (MAX_PATH_CHARS - 4) + ".txt") == (
        "x" * (MAX_PATH_CHARS - 4) + ".txt"
    )
    assert validate_relative_path("Báo cáo.md") == "Báo cáo.md"
    # Tên có dấu chấm giữa (không phải hidden) vẫn hợp lệ.
    assert validate_relative_path("a.b.txt") == "a.b.txt"


@pytest.mark.parametrize(
    "value",
    [
        "/abs",
        "\\abs",
        "C:\\abs",
        "../up",
        "a/../b",
        ".git",
        "sub/.git",
        "a//b",
        "a\x00b",
        "x" * (MAX_PATH_CHARS + 1),
        "CON",
        "nul",
        123,
    ],
)
def test_validate_dir_path_rejects(value):
    with pytest.raises(WorkspaceError):
        validate_dir_path(value)


def test_validate_dir_path_accepts_root_and_relative():
    for value in ("", None, ".", "./", ".\\"):
        assert validate_dir_path(value) == ""
    assert validate_dir_path("notes") == "notes"
    assert validate_dir_path("sub\\notes\\") == "sub/notes"
    assert validate_dir_path("a.b") == "a.b"


def test_validate_content_rules():
    assert validate_content("") == ""
    assert validate_content("x" * MAX_CONTENT_CHARS) == "x" * MAX_CONTENT_CHARS
    with pytest.raises(WorkspaceError):
        validate_content("x" * (MAX_CONTENT_CHARS + 1))
    with pytest.raises(WorkspaceError):
        validate_content("a\x00b")
    with pytest.raises(WorkspaceError):
        validate_content(None)
    with pytest.raises(WorkspaceError):
        validate_content(123)


def test_clip_text():
    assert clip_text("ngắn", 10) == "ngắn"
    assert clip_text("abcdef", 3) == "ab…"
    assert clip_text("abcdef", 0) == ""
    assert clip_text("abcdef", -1) == ""
    assert clip_text(None) == ""  # type: ignore[arg-type]
    long = "x" * (MAX_READ_RESULT_CHARS + 50)
    out = clip_text(long)
    assert len(out) == MAX_READ_RESULT_CHARS and out.endswith("…")


def test_default_workspace_dir_is_under_app_dir():
    from vat.paths import app_dir

    assert default_workspace_dir() == app_dir() / "workspace"


# ---------------------------------------------------------------------------
# WorkspaceFiles
# ---------------------------------------------------------------------------
def test_workspace_write_read_append_list(tmp_path):
    ws = WorkspaceFiles(tmp_path / "workspace")
    # Chưa có thư mục workspace → list vẫn an toàn.
    assert "Workspace trống" in ws.list_files()

    msg = ws.write_file("notes/ghichu.txt", "Xin chào")
    assert msg == "Đã ghi 8 ký tự vào notes/ghichu.txt"
    assert ws.read_file("notes/ghichu.txt") == "Xin chào"

    msg = ws.append_file("notes/ghichu.txt", "\nDòng 2")
    assert msg == "Đã thêm 7 ký tự vào notes/ghichu.txt"
    assert ws.read_file("notes/ghichu.txt") == "Xin chào\nDòng 2"

    # Ghi đè bằng write_file.
    assert ws.write_file("notes/ghichu.txt", "mới") == "Đã ghi 3 ký tự vào notes/ghichu.txt"
    assert ws.read_file("notes/ghichu.txt") == "mới"

    # Tạo file rỗng cũng được.
    assert ws.write_file("empty.log", "") == "Đã ghi 0 ký tự vào empty.log"
    assert ws.read_file("empty.log") == ""

    # Đường dẫn có dấu gạch chéo ngược được chuẩn hoá.
    assert ws.write_file("sub\\b.md", "md") == "Đã ghi 2 ký tự vào sub/b.md"
    assert (tmp_path / "workspace" / "sub" / "b.md").read_text(encoding="utf-8") == "md"

    listing = ws.list_files()
    assert "notes/" in listing and "sub/" in listing
    assert "empty.log (0 bytes)" in listing
    sub_listing = ws.list_files("notes")
    assert "ghichu.txt" in sub_listing
    root_listing = ws.list_files(None)
    assert "notes/" in root_listing


def test_workspace_list_hides_hidden_and_disallowed_files(tmp_path):
    root = tmp_path / "workspace"
    _write(root / ".secret.txt", "hidden")
    _write(root / "bad.exe", "binary")
    _write(root / "ok.txt", "hello")
    _write(root / "sub" / "inside.md", "md")
    ws = WorkspaceFiles(root)
    listing = ws.list_files()
    assert "ok.txt (5 bytes)" in listing
    assert "sub/" in listing
    assert ".secret.txt" not in listing and "bad.exe" not in listing
    sub = ws.list_files("sub")
    assert "inside.md (2 bytes)" in sub
    with pytest.raises(WorkspaceError):
        ws.list_files("ok.txt")
    with pytest.raises(WorkspaceError):
        ws.list_files("missing")
    with pytest.raises(WorkspaceError):
        ws.list_files("../outside")


def test_workspace_list_truncates_after_max_entries(tmp_path):
    root = tmp_path / "workspace"
    for i in range(MAX_LIST_ENTRIES + 5):
        _write(root / f"f{i:03d}.txt", "x")
    ws = WorkspaceFiles(root)
    listing = ws.list_files()
    assert "… (còn nữa)" in listing
    numbered = [line for line in listing.splitlines() if line.startswith("f")]
    assert len(numbered) == MAX_LIST_ENTRIES


def test_workspace_errors_for_missing_dirs_and_oversized_files(tmp_path):
    root = tmp_path / "workspace"
    ws = WorkspaceFiles(root)

    with pytest.raises(WorkspaceError):
        ws.write_file("a.txt", "x" * (MAX_CONTENT_CHARS + 1))
    with pytest.raises(WorkspaceError):
        ws.write_file("../a.txt", "x")
    with pytest.raises(WorkspaceError):
        ws.write_file("a.exe", "x")

    # Đích là thư mục.
    (root / "folder.txt").mkdir(parents=True)
    with pytest.raises(WorkspaceError):
        ws.write_file("folder.txt", "x")
    with pytest.raises(WorkspaceError):
        ws.append_file("folder.txt", "x")
    with pytest.raises(WorkspaceError):
        ws.read_file("folder.txt")

    # File chưa tồn tại.
    with pytest.raises(WorkspaceError):
        ws.read_file("missing.txt")

    # Đọc file quá 100 KB.
    (root / "big.log").write_bytes(b"A" * (100 * 1024 + 1))
    with pytest.raises(WorkspaceError) as info:
        ws.read_file("big.log")
    assert "quá lớn" in str(info.value)

    # Ghi thêm làm file vượt 100 KB.
    (root / "almost.log").write_bytes(b"A" * (100 * 1024 - 2))
    with pytest.raises(WorkspaceError) as info:
        ws.append_file("almost.log", "abc")
    assert "quá lớn" in str(info.value)
    assert (root / "almost.log").stat().st_size == 100 * 1024 - 2

    # Ghi thêm vừa đủ 100 KB thì được.
    (root / "exact.log").write_bytes(b"A" * (100 * 1024 - 3))
    ws.append_file("exact.log", "abc")
    assert (root / "exact.log").stat().st_size == 100 * 1024


def test_workspace_path_component_is_a_file(tmp_path):
    root = tmp_path / "workspace"
    ws = WorkspaceFiles(root)
    ws.write_file("a.txt", "x")
    with pytest.raises(WorkspaceError):
        ws.write_file("a.txt/b.txt", "y")


def _symlink_or_skip(src: Path, dst: Path, *, target_is_directory: bool = False) -> None:
    try:
        os.symlink(src, dst, target_is_directory=target_is_directory)
    except (OSError, NotImplementedError) as exc:  # Windows cần quyền đặc biệt
        pytest.skip(f"không tạo được symlink: {exc}")


def test_workspace_blocks_symlink_escape(tmp_path):
    root = tmp_path / "workspace"
    ws = WorkspaceFiles(root)
    ws.write_file("real.txt", "trong workspace")
    outside = tmp_path / "outside.txt"
    outside.write_text("bí mật ngoài workspace", encoding="utf-8")
    _symlink_or_skip(outside, root / "link.txt")

    with pytest.raises(WorkspaceError):
        ws.read_file("link.txt")
    with pytest.raises(WorkspaceError):
        ws.write_file("link.txt", "ghi đè")
    with pytest.raises(WorkspaceError):
        ws.append_file("link.txt", "thêm")
    assert outside.read_text(encoding="utf-8") == "bí mật ngoài workspace"
    listing = ws.list_files()
    assert "real.txt" in listing and "link.txt" not in listing

    # Symlink thư mục trỏ ra ngoài.
    outdir = tmp_path / "outside_dir"
    outdir.mkdir()
    _symlink_or_skip(outdir, root / "linkdir", target_is_directory=True)
    with pytest.raises(WorkspaceError):
        ws.write_file("linkdir/x.txt", "x")
    with pytest.raises(WorkspaceError):
        ws.list_files("linkdir")
    assert not (outdir / "x.txt").exists()

    # Symlink nội bộ trỏ tới file hợp lệ trong workspace thì vẫn đọc được.
    _symlink_or_skip(root / "real.txt", root / "alias.txt")
    assert ws.read_file("alias.txt") == "trong workspace"


# ---------------------------------------------------------------------------
# App đường dẫn cài đặt mở rộng
# ---------------------------------------------------------------------------
def test_known_app_paths_cover_new_apps(tmp_path, monkeypatch):
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "APPDATA"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "PF"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LA"))

    def names(app: str) -> list[str]:
        out = []
        for path in _known_app_paths(app):
            out.append(path.as_posix().lower())
        return out

    assert any(p.endswith("microsoft office/root/office16/winword.exe") for p in names("word"))
    assert any(p.endswith("microsoft office/root/office16/excel.exe") for p in names("excel"))
    assert any(p.endswith("microsoft office/root/office16/powerpnt.exe") for p in names("powerpoint"))
    assert any(p.endswith("microsoft office/root/office16/outlook.exe") for p in names("outlook"))
    assert any(p.endswith("mozilla firefox/firefox.exe") for p in names("firefox"))
    assert any(p.endswith("bravesoftware/brave-browser/application/brave.exe") for p in names("brave"))
    assert any(p.endswith("coccoc/browser/application/browser.exe") for p in names("coccoc"))
    assert any(p.endswith("zalo/zalo.exe") for p in names("zalo"))
    assert any(p.endswith("telegram desktop/telegram.exe") for p in names("telegram"))
    assert any(p.endswith("microsoft vs code/code.exe") for p in names("vscode"))
    assert any(p.endswith("videolan/vlc/vlc.exe") for p in names("vlc"))
    assert names("unknown-app") == []
    # Không bao giờ có shell/registry trong danh sách đường dẫn.
    joined = " ".join(names("word") + names("firefox") + names("vlc")).lower()
    assert "cmd.exe" not in joined and "powershell" not in joined and "regedit" not in joined
