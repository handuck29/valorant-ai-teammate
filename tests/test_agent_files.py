import pytest
from vat.pc_agent.files import (
    apply_patch,
    delete_file,
    list_dir,
    read_file,
    write_file,
)
from vat.pc_agent.security import UnsafeRequest


def test_write_then_read(tmp_path):
    write_file(tmp_path, "a/b.txt", "xin chào")
    assert read_file(tmp_path, "a/b.txt")["content"] == "xin chào"


def test_write_creates_dirs(tmp_path):
    write_file(tmp_path, "deep/nest/file.py", "x = 1\n")
    assert (tmp_path / "deep/nest/file.py").is_file()


def test_write_makes_backup(tmp_path):
    write_file(tmp_path, "f.txt", "old")
    r = write_file(tmp_path, "f.txt", "new")
    assert r["backup"] == "f.txt.bak"
    assert (tmp_path / "f.txt.bak").read_text() == "old"


def test_write_blocks_git_dir(tmp_path):
    with pytest.raises(UnsafeRequest):
        write_file(tmp_path, ".git/config", "x")


def test_write_blocks_venv(tmp_path):
    with pytest.raises(UnsafeRequest):
        write_file(tmp_path, ".venv/lib/x.py", "x")


def test_write_refuses_oversized_content(tmp_path):
    with pytest.raises(UnsafeRequest):
        write_file(tmp_path, "big.txt", "x" * 2_100_000)


def test_read_missing_file_raises(tmp_path):
    with pytest.raises(UnsafeRequest):
        read_file(tmp_path, "khong-co.txt")


def test_read_binary_returns_base64(tmp_path):
    p = tmp_path / "img.png"
    p.write_bytes(b"\x89PNG\x00\x01\x02")
    r = read_file(tmp_path, "img.png")
    assert "content_b64" in r and "content" not in r


def test_read_oversized_truncated(tmp_path):
    (tmp_path / "big.log").write_text("a" * 500_000)
    r = read_file(tmp_path, "big.log", max_bytes=1000)
    assert r["truncated"] is True


def test_list_dir(tmp_path):
    (tmp_path / "sub").mkdir()
    write_file(tmp_path, "x.py", "1")
    entries = {e["name"]: e for e in list_dir(tmp_path)["entries"]}
    assert entries["x.py"]["type"] == "file"
    assert entries["sub"]["type"] == "dir"


def test_list_dir_hides_pycache(tmp_path):
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "a.py").write_text("1")
    names = [e["name"] for e in list_dir(tmp_path)["entries"]]
    assert "__pycache__" not in names and "a.py" in names


def test_patch_replaces_unique(tmp_path):
    write_file(tmp_path, "m.py", "a = 1\nb = 2\n")
    r = apply_patch(tmp_path, "m.py", "a = 1", "a = 3")
    assert r["replaced"] == 1
    assert (tmp_path / "m.py").read_text().startswith("a = 3")


def test_patch_rejects_ambiguous(tmp_path):
    write_file(tmp_path, "m.py", "x\nx\n")
    with pytest.raises(UnsafeRequest):
        apply_patch(tmp_path, "m.py", "x", "y")


def test_patch_replace_all(tmp_path):
    write_file(tmp_path, "m.py", "x\nx\n")
    r = apply_patch(tmp_path, "m.py", "x", "y", replace_all=True)
    assert r["replaced"] == 2
    assert (tmp_path / "m.py").read_text() == "y\ny\n"


def test_patch_missing_text_raises(tmp_path):
    write_file(tmp_path, "m.py", "abc")
    with pytest.raises(UnsafeRequest):
        apply_patch(tmp_path, "m.py", "zzz", "y")


def test_delete_file(tmp_path):
    write_file(tmp_path, "tmp.txt", "x")
    assert delete_file(tmp_path, "tmp.txt")["deleted"] is True
    assert not (tmp_path / "tmp.txt").exists()


def test_delete_blocks_protected(tmp_path):
    with pytest.raises(UnsafeRequest):
        delete_file(tmp_path, ".git/HEAD")
