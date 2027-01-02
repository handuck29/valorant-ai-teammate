"""Chọn thiết bị âm thanh. Hàm thuần để test được ngoài Windows."""

from __future__ import annotations

from vat.deps import describe_import_failure

_backend_error = ""


def audio_backend_error() -> str:
    """Lỗi nạp/khởi tạo backend âm thanh gần nhất ("" nếu bình thường)."""
    return _backend_error


def _set_backend_error(message: str) -> None:
    global _backend_error
    _backend_error = message


class DeviceError(Exception):
    """Thiết bị âm thanh thiếu hoặc sai, kèm hướng dẫn tiếng Việt."""


def describe_missing(kind: str) -> str:
    return (
        f"Không tìm thấy {kind}. Cài VB-Audio Virtual Cable "
        "(https://vb-audio.com/Cable/), khởi động lại máy, rồi bấm Kiểm tra lại."
    )


def pick_device(names: list[str], wanted: str) -> str | None:
    """Find a device by case-insensitive substring. Empty `wanted` = system default."""
    needle = (wanted or "").strip().lower()
    if not needle:
        return None
    for name in names:
        if needle in name.lower():
            return name
    return None


def require_cable(names: list[str]) -> str:
    """Return the cable device name, or explain how to install it."""
    for name in names:
        if "cable" in name.lower():
            return name
    raise DeviceError(describe_missing("VB-Audio Virtual Cable"))


def find_cable_input(names: list[str]) -> str | None:
    """`CABLE Input` is the playback side the app writes the mixed voice into."""
    for name in names:
        low = name.lower()
        if "cable input" in low:
            return name
    return None


def find_cable_output(names: list[str]) -> str | None:
    """`CABLE Output` is the recording side Valorant selects as its microphone."""
    for name in names:
        low = name.lower()
        if "cable output" in low:
            return name
    return None


def _query_devices() -> list:
    """Return sounddevice's device list; remember why if the backend fails."""
    try:
        import sounddevice as sd
    except Exception as exc:  # noqa: BLE001 - report a real reason, not just []
        _set_backend_error(
            describe_import_failure(
                "sounddevice (PortAudio)",
                exc,
                purpose="đọc/ghi thiết bị âm thanh",
                install_hint='pip install -e ".[windows]"',
                frozen_hint=(
                    "Bản .exe thiếu hoặc không nạp được sounddevice/PortAudio "
                    "để dùng âm thanh"
                ),
            )
        )
        return []
    try:
        devices = list(sd.query_devices())
    except Exception as exc:  # noqa: BLE001 - PortAudio init/driver error
        _set_backend_error(
            f"Không đọc được thiết bị âm thanh: {type(exc).__name__}: {exc}"
        )
        return []
    _set_backend_error("")
    return devices


def list_input_devices() -> list[str]:
    return [
        d["name"]
        for d in _query_devices()
        if d.get("max_input_channels", 0) > 0
    ]


def list_output_devices() -> list[str]:
    return [
        d["name"]
        for d in _query_devices()
        if d.get("max_output_channels", 0) > 0
    ]
