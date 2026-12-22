"""Đường dẫn làm việc: cạnh file .exe khi đóng gói, cwd khi chạy từ mã nguồn."""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """True when running inside a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """Folder that holds config.toml, persona.md and logs/.

    In a one-file .exe `Path.cwd()` is wherever the user happened to launch from
    (Desktop, Start menu, ...), so config would be written to random places.
    Next to the exe is what people expect: copy the app to a folder, double-click.
    """
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def logs_path(name: str = "") -> Path:
    folder = app_dir() / "logs"
    return folder / name if name else folder
