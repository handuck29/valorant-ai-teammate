"""Watchdog: giữ mic → cable kể cả khi tiến trình chính chết."""

from __future__ import annotations

import argparse
import os
import sys
import time


def parent_alive(pid: int) -> bool:
    """True when the process still exists."""
    if pid <= 0:
        return False
    if sys.platform.startswith("win"):  # pragma: no cover - Windows only
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid
        )
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def forward_mic_to_cable(mic: str, cable: str, parent_pid: int, *, grace_s: float = 30.0) -> None:
    """Copy the real microphone into the cable until the parent dies."""
    import sounddevice as sd  # imported here so the module loads anywhere

    with sd.RawInputStream(device=mic or None, channels=1, samplerate=48000, dtype="int16") as src:
        with sd.RawOutputStream(device=cable or None, channels=1, samplerate=48000, dtype="int16") as dst:
            deadline = None
            while True:
                data, overflowed = src.read(1024)
                dst.write(bytes(data))
                if parent_alive(parent_pid):
                    deadline = None
                    continue
                if deadline is None:
                    deadline = time.monotonic() + grace_s
                elif time.monotonic() >= deadline:
                    return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mic watchdog for May")
    parser.add_argument("--mic", default="")
    parser.add_argument("--cable", default="")
    parser.add_argument("--parent-pid", type=int, required=True)
    args = parser.parse_args(argv)

    try:
        forward_mic_to_cable(args.mic, args.cable, args.parent_pid)
    except Exception as exc:  # pragma: no cover
        print(f"Watchdog dừng: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
