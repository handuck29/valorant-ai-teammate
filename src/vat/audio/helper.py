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


def _default_open_streams(mic: str, cable: str):
    import sounddevice as sd  # imported lazily so tests run without audio

    src = sd.RawInputStream(device=mic or None, channels=1, samplerate=48000, dtype="int16")
    dst = sd.RawOutputStream(device=cable or None, channels=1, samplerate=48000, dtype="int16")
    src.start()
    dst.start()
    return src, dst


def forward_mic_to_cable(
    mic: str,
    cable: str,
    parent_pid: int,
    *,
    grace_s: float = 30.0,
    alive=None,
    open_streams=None,
    clock=None,
) -> None:
    """Copy the real microphone into the cable while the main app is dead.

    While the parent lives the helper stays silent (the app owns the mic).
    When the parent disappears it takes over for up to ``grace_s`` seconds
    (<= 0 means forever), so the user's mic never goes quiet mid-round.
    """
    alive = alive or parent_alive
    clock = clock or time.monotonic
    open_streams = open_streams or _default_open_streams

    src, dst = open_streams(mic, cable)
    deadline: float | None = None
    try:
        while True:
            data, _overflow = src.read(1024)
            if not data:
                break
            if alive(parent_pid):
                deadline = None
                continue
            if grace_s > 0:
                now = clock()
                if deadline is None:
                    deadline = now + grace_s
                elif now >= deadline:
                    break
            dst.write(bytes(data))
    finally:
        for stream in (src, dst):
            try:
                stream.stop()
            except Exception:  # noqa: BLE001 - best effort cleanup
                pass
            try:
                stream.close()
            except Exception:  # noqa: BLE001 - best effort cleanup
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mic watchdog for May")
    parser.add_argument("--mic", default="")
    parser.add_argument("--cable", default="")
    parser.add_argument("--parent-pid", type=int, required=True)
    parser.add_argument("--grace-s", type=float, default=30.0)
    args = parser.parse_args(argv)

    try:
        forward_mic_to_cable(
            args.mic, args.cable, args.parent_pid, grace_s=args.grace_s
        )
    except Exception as exc:  # pragma: no cover
        print(f"Watchdog dừng: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
