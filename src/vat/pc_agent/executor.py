"""Chạy lệnh và quản lý tiến trình app trên máy người dùng."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vat.pc_agent.security import clamp_timeout, validate_command

MAX_OUTPUT_CHARS = 200_000


@dataclass
class CommandResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "argv": self.argv,
            "returncode": self.returncode,
            "stdout": self.stdout[-MAX_OUTPUT_CHARS:],
            "stderr": self.stderr[-MAX_OUTPUT_CHARS:],
            "duration_s": round(self.duration_s, 3),
            "timed_out": self.timed_out,
        }


def run_command(
    argv: list[str],
    *,
    root: Path,
    timeout_s: float = 120.0,
    env_extra: dict[str, str] | None = None,
    allow_code: bool = False,
) -> CommandResult:
    """Chạy lệnh không qua shell, trong thư mục dự án."""
    args = validate_command(argv, root=root, allow_code=allow_code)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    if env_extra:
        env.update(env_extra)

    from vat.proc import hidden_process_kwargs

    started = time.monotonic()
    try:
        proc = subprocess.run(
            args,
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=clamp_timeout(timeout_s),
            env=env,
            **hidden_process_kwargs(),
        )
        return CommandResult(
            argv=args,
            returncode=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            duration_s=time.monotonic() - started,
        )
    except subprocess.TimeoutExpired as exc:
        return CommandResult(
            argv=args,
            returncode=-1,
            stdout=(exc.stdout or "") if isinstance(exc.stdout, str) else "",
            stderr=(exc.stderr or "") if isinstance(exc.stderr, str) else "",
            duration_s=time.monotonic() - started,
            timed_out=True,
        )


@dataclass
class ManagedProcess:
    """Một tiến trình dài hạn (thường là `python -m vat`) kèm log gần đây."""

    name: str
    argv: list[str]
    proc: subprocess.Popen
    started_at: float
    lines: deque[str] = field(default_factory=lambda: deque(maxlen=2000))

    def snapshot(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "argv": self.argv,
            "pid": self.proc.pid,
            "running": self.proc.poll() is None,
            "returncode": self.proc.poll(),
            "uptime_s": round(time.monotonic() - self.started_at, 1),
        }


class ProcessManager:
    """Bật/tắt app và giữ log để đọc từ xa."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._lock = threading.Lock()
        self._procs: dict[str, ManagedProcess] = {}
        self._readers: list[threading.Thread] = []

    def start(
        self,
        argv: list[str],
        *,
        name: str = "vat",
        env_extra: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        args = validate_command(argv, root=self.root)
        with self._lock:
            existing = self._procs.get(name)
            if existing is not None and existing.proc.poll() is None:
                return {"started": False, "reason": "đang chạy", **existing.snapshot()}

            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUNBUFFERED"] = "1"
            if env_extra:
                env.update(env_extra)

            from vat.proc import hidden_process_kwargs

            proc = subprocess.Popen(
                args,
                cwd=str(self.root),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                **hidden_process_kwargs(),
            )
            managed = ManagedProcess(
                name=name, argv=args, proc=proc, started_at=time.monotonic()
            )
            self._procs[name] = managed
            reader = threading.Thread(
                target=self._pump, args=(managed,), daemon=True
            )
            reader.start()
            self._readers.append(reader)
            return {"started": True, **managed.snapshot()}

    def _pump(self, managed: ManagedProcess) -> None:
        stream = managed.proc.stdout
        if stream is None:
            return
        for line in stream:
            managed.lines.append(line.rstrip("\n"))
        managed.lines.append(f"[kết thúc, mã {managed.proc.poll()}]")

    def stop(self, name: str = "vat", *, timeout_s: float = 10.0) -> dict[str, Any]:
        with self._lock:
            managed = self._procs.get(name)
            if managed is None:
                return {"stopped": False, "reason": "không có tiến trình"}
            if managed.proc.poll() is not None:
                return {"stopped": False, "reason": "đã dừng", **managed.snapshot()}

            managed.proc.terminate()
            try:
                managed.proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                managed.proc.kill()
                managed.proc.wait(timeout=5)
            return {"stopped": True, **managed.snapshot()}

    def logs(self, name: str = "vat", *, tail: int = 200) -> dict[str, Any]:
        managed = self._procs.get(name)
        if managed is None:
            return {"lines": [], "running": False}
        tail = max(1, min(int(tail), 2000))
        return {
            "lines": list(managed.lines)[-tail:],
            "running": managed.proc.poll() is None,
            **managed.snapshot(),
        }

    def status(self) -> dict[str, Any]:
        return {name: p.snapshot() for name, p in self._procs.items()}

    def stop_all(self) -> None:
        for name in list(self._procs):
            self.stop(name)


def which_python() -> str:
    """Đường dẫn python đang chạy agent — dùng cho tiến trình con."""
    return sys.executable or shutil.which("python") or "python"
