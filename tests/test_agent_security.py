import pytest
from vat.pc_agent.security import (
    UnsafeRequest,
    clamp_timeout,
    resolve_within,
    token_ok,
    validate_command,
)


def test_token_compare():
    assert token_ok("abc", "abc")
    assert not token_ok("abc", "abd")
    assert not token_ok("", "abc")
    assert not token_ok("abc", "")


def test_resolve_inside_root(tmp_path):
    assert resolve_within(tmp_path, "src/a.py") == (tmp_path / "src/a.py").resolve()


def test_resolve_blocks_parent_escape(tmp_path):
    with pytest.raises(UnsafeRequest):
        resolve_within(tmp_path, "../outside.txt")


def test_resolve_blocks_absolute(tmp_path):
    with pytest.raises(UnsafeRequest):
        resolve_within(tmp_path, "/etc/passwd")


def test_resolve_blocks_symlink_escape(tmp_path):
    outside = tmp_path.parent / "outside_dir"
    outside.mkdir(exist_ok=True)
    link = tmp_path / "link"
    if not link.exists():
        link.symlink_to(outside)
    with pytest.raises(UnsafeRequest):
        resolve_within(tmp_path, "link/secret.txt")


def test_allows_python_module(tmp_path):
    assert validate_command(["python", "-m", "pytest", "-q"], root=tmp_path)


def test_blocks_unknown_program(tmp_path):
    with pytest.raises(UnsafeRequest):
        validate_command(["curl", "http://x"], root=tmp_path)


def test_blocks_rm(tmp_path):
    with pytest.raises(UnsafeRequest):
        validate_command(["rm", "-rf", "/"], root=tmp_path)


def test_blocks_python_c_by_default(tmp_path):
    with pytest.raises(UnsafeRequest):
        validate_command(["python", "-c", "print(1)"], root=tmp_path)


def test_allows_python_c_when_enabled(tmp_path):
    assert validate_command(["python", "-c", "print(1)"], root=tmp_path, allow_code=True)


def test_blocks_unknown_module(tmp_path):
    with pytest.raises(UnsafeRequest):
        validate_command(["python", "-m", "http.server"], root=tmp_path)


def test_blocks_script_outside_project(tmp_path):
    with pytest.raises(UnsafeRequest):
        validate_command(["python", "../../evil.py"], root=tmp_path)


def test_allows_script_inside_project(tmp_path):
    assert validate_command(["python", "scripts/setup_check.py"], root=tmp_path)


def test_allows_version_flag(tmp_path):
    assert validate_command(["python", "-V"], root=tmp_path)


def test_rejects_empty_command(tmp_path):
    with pytest.raises(UnsafeRequest):
        validate_command([], root=tmp_path)


def test_rejects_non_string_args(tmp_path):
    with pytest.raises(UnsafeRequest):
        validate_command(["python", 3], root=tmp_path)  # type: ignore[list-item]


def test_clamp_timeout():
    assert clamp_timeout(None, 60) == 60
    assert clamp_timeout(0, 60) == 1.0
    assert clamp_timeout(99999, 60) == 600.0
    assert clamp_timeout("abc", 60) == 60
