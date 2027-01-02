"""Chẩn đoán thư viện đi kèm cho lệnh ``--check-libs``.

Bản ``MayValorant.exe`` chạy ở quán net thường không có Python/pip; khi một
thành phần đi kèm không nạp được (thiếu DLL, bị antivirus chặn, thiếu module
do đóng gói), người dùng cần biết chính xác thành phần nào và vì sao. Lệnh
``MayValorant.exe --check-libs`` in danh sách này mà không cần config/API.
"""

from __future__ import annotations

import importlib
import platform
import sys
from dataclasses import dataclass
from typing import Callable

from vat import paths
from vat.deps import describe_import_failure, looks_like_missing_module

OK_STATUS = "ok"
FAIL_STATUS = "fail"
WARN_STATUS = "warn"
SKIP_STATUS = "skip"

_MARKS = {
    OK_STATUS: "[ok]",
    FAIL_STATUS: "[x]",
    WARN_STATUS: "[!]",
    SKIP_STATUS: "[-]",
}


@dataclass(frozen=True)
class LibCheck:
    name: str
    status: str
    detail: str
    required: bool = False


@dataclass(frozen=True)
class _ModuleSpec:
    module: str
    label: str
    purpose: str
    install_hint: str
    frozen_hint: str
    required: bool
    source_optional: bool = False
    windows_only: bool = False


_SPECS: tuple[_ModuleSpec, ...] = (
    _ModuleSpec(
        "numpy",
        "numpy",
        "tính toán âm thanh/ảnh",
        "pip install numpy",
        "Bản .exe thiếu hoặc không nạp được numpy (tính toán âm thanh/ảnh)",
        True,
    ),
    _ModuleSpec(
        "sounddevice",
        "sounddevice/PortAudio",
        "thu micro, phát âm thanh",
        'pip install -e ".[windows]"',
        "Bản .exe thiếu hoặc không nạp được sounddevice/PortAudio (âm thanh)",
        True,
    ),
    _ModuleSpec(
        "pyaudiowpatch",
        "PyAudioWPatch (WASAPI loopback)",
        "thu âm thanh đồng đội trong game",
        "pip install PyAudioWPatch",
        "Bản .exe thiếu hoặc không nạp được PyAudioWPatch (loopback âm thanh game)",
        True,
        windows_only=True,
    ),
    _ModuleSpec(
        "aiohttp",
        "aiohttp",
        "mạng cho edge-tts",
        "pip install aiohttp",
        "Bản .exe thiếu hoặc không nạp được aiohttp (mạng cho edge-tts)",
        True,
        source_optional=True,
    ),
    _ModuleSpec(
        "edge_tts",
        "edge-tts",
        "giọng đọc dự phòng miễn phí",
        "pip install edge-tts",
        "Bản .exe thiếu hoặc không nạp được edge-tts (giọng đọc dự phòng)",
        True,
        source_optional=True,
    ),
    _ModuleSpec(
        "imageio_ffmpeg",
        "imageio-ffmpeg",
        "ffmpeg giải mã giọng edge-tts",
        "pip install imageio-ffmpeg",
        "Bản .exe thiếu hoặc không nạp được imageio-ffmpeg (giải mã giọng edge-tts)",
        True,
        source_optional=True,
    ),
    _ModuleSpec(
        "PIL",
        "Pillow",
        "xử lý ảnh màn hình",
        'pip install -e ".[vision]"',
        "Bản .exe thiếu hoặc không nạp được Pillow (xử lý ảnh màn hình)",
        False,
    ),
    _ModuleSpec(
        "mss",
        "mss",
        "chụp màn hình dự phòng",
        'pip install -e ".[vision]"',
        "Bản .exe thiếu hoặc không nạp được mss (chụp màn hình dự phòng)",
        False,
    ),
    _ModuleSpec(
        "dxcam",
        "dxcam",
        "chụp màn hình DXGI",
        'pip install -e ".[vision]"',
        "Bản .exe thiếu hoặc không nạp được dxcam (chụp màn hình DXGI)",
        False,
    ),
    _ModuleSpec(
        "webview",
        "pywebview",
        "cửa sổ ứng dụng",
        'pip install -e ".[windows]"',
        "Bản .exe thiếu hoặc không nạp được pywebview (cửa sổ ứng dụng)",
        False,
    ),
    _ModuleSpec(
        "tkinter",
        "tkinter",
        "overlay vẽ màn hình",
        "cài Python kèm Tcl/Tk (tùy chọn)",
        "Bản .exe thiếu hoặc không nạp được tkinter (overlay vẽ màn hình)",
        False,
    ),
)


def _probe_module(
    spec: _ModuleSpec,
    *,
    frozen: bool,
    importer: Callable[[str], object],
) -> LibCheck:
    try:
        mod = importer(spec.module)
    except Exception as exc:  # noqa: BLE001 - diagnostics must never crash
        detail = describe_import_failure(
            spec.label,
            exc,
            purpose=spec.purpose,
            install_hint=spec.install_hint,
            frozen_hint=spec.frozen_hint,
            frozen=frozen,
        )
        if spec.required and not (spec.source_optional and not frozen):
            status = FAIL_STATUS
        else:
            status = WARN_STATUS
        return LibCheck(spec.label, status, detail, spec.required)
    version = getattr(mod, "__version__", "")
    detail = "đã nạp" + (f" (phiên bản {version})" if version else "")
    return LibCheck(spec.label, OK_STATUS, detail, spec.required)


def _probe_ffmpeg(
    *,
    frozen: bool,
    ffmpeg_diagnostic: Callable[[], tuple[str | None, str]] | None,
) -> LibCheck:
    if ffmpeg_diagnostic is None:
        from vat.pipeline.tts import ffmpeg_diagnostic as _default

        ffmpeg_diagnostic = _default
    try:
        exe, reason = ffmpeg_diagnostic()
    except Exception as exc:  # noqa: BLE001 - diagnostics must never crash
        exe, reason = None, f"{type(exc).__name__}: {exc}"
    if exe:
        return LibCheck("ffmpeg", OK_STATUS, str(exe), True)
    status = FAIL_STATUS if frozen else WARN_STATUS
    return LibCheck(
        "ffmpeg",
        status,
        reason or "Không tìm thấy ffmpeg (PATH hoặc bản đi kèm imageio-ffmpeg).",
        True,
    )


def _probe_bundled_ffmpeg(importer: Callable[[str], object]) -> LibCheck:
    """Kiểm tra riêng ffmpeg đi kèm, kể cả khi PATH có ffmpeg khác."""
    try:
        mod = importer("imageio_ffmpeg")
        exe = mod.get_ffmpeg_exe()
    except Exception as exc:  # noqa: BLE001
        return LibCheck(
            "ffmpeg (bản đi kèm)",
            FAIL_STATUS,
            "Bản .exe không chạy được ffmpeg đi kèm (có thể bị antivirus chặn "
            f"hoặc thiếu DLL): {type(exc).__name__}: {exc}. "
            "Hãy tải lại MayValorant.exe; nếu vẫn lỗi, gửi dòng này khi báo lỗi.",
            True,
        )
    if not exe:
        return LibCheck(
            "ffmpeg (bản đi kèm)",
            FAIL_STATUS,
            "Bản .exe không có ffmpeg đi kèm hợp lệ — hãy tải lại MayValorant.exe.",
            True,
        )
    return LibCheck("ffmpeg (bản đi kèm)", OK_STATUS, str(exe), True)


def _probe_faster_whisper(
    *, frozen: bool, importer: Callable[[str], object]
) -> LibCheck:
    try:
        mod = importer("faster_whisper")
    except Exception as exc:  # noqa: BLE001
        if frozen and looks_like_missing_module(exc):
            return LibCheck(
                "faster-whisper",
                SKIP_STATUS,
                "Không kèm trong bản .exe (tùy chọn — cần API có STT, hoặc bản mã nguồn).",
                False,
            )
        detail = describe_import_failure(
            "faster-whisper",
            exc,
            purpose="nhận giọng nói cục bộ",
            install_hint="pip install faster-whisper",
            frozen_hint=(
                "Bản .exe không nạp được faster-whisper (không bắt buộc; "
                "hãy dùng provider có STT)"
            ),
            frozen=frozen,
        )
        return LibCheck("faster-whisper", WARN_STATUS, detail, False)
    version = getattr(mod, "__version__", "")
    detail = "đã nạp" + (f" (phiên bản {version})" if version else "")
    return LibCheck("faster-whisper", OK_STATUS, detail, False)


def run_library_checks(
    *,
    platform_name: str | None = None,
    frozen: bool | None = None,
    importer: Callable[[str], object] | None = None,
    ffmpeg_diagnostic: Callable[[], tuple[str | None, str]] | None = None,
) -> list[LibCheck]:
    """Import thử từng thư viện và trả kết quả (không cần config/API)."""
    plat = platform_name or sys.platform
    is_frozen = paths.is_frozen() if frozen is None else bool(frozen)
    import_module = importer or importlib.import_module
    checks: list[LibCheck] = []
    for spec in _SPECS:
        if spec.windows_only and plat != "win32":
            checks.append(
                LibCheck(spec.label, SKIP_STATUS, "Chỉ cần trên Windows.", spec.required)
            )
            continue
        checks.append(_probe_module(spec, frozen=is_frozen, importer=import_module))
    checks.append(_probe_ffmpeg(frozen=is_frozen, ffmpeg_diagnostic=ffmpeg_diagnostic))
    if is_frozen:
        checks.append(_probe_bundled_ffmpeg(import_module))
    checks.append(_probe_faster_whisper(frozen=is_frozen, importer=import_module))
    return checks


def format_report(
    checks: list[LibCheck],
    *,
    platform_name: str | None = None,
    frozen: bool | None = None,
    python_version: str | None = None,
) -> str:
    """Định dạng kết quả kiểm tra thư viện thành văn bản tiếng Việt."""
    plat = platform_name or sys.platform
    is_frozen = paths.is_frozen() if frozen is None else bool(frozen)
    py_ver = python_version or platform.python_version()
    mode = "bản .exe đóng gói" if is_frozen else "chạy mã nguồn"
    lines = [
        "== Thư viện đi kèm ==",
        f"Hệ điều hành: {plat} · Python {py_ver} · {mode}",
    ]
    for check in checks:
        mark = _MARKS.get(check.status, "[?]")
        optional = (
            " (tùy chọn)"
            if not check.required and check.status not in (OK_STATUS, SKIP_STATUS)
            else ""
        )
        lines.append(f"{mark} {check.name}{optional}: {check.detail}")
    fails = [c for c in checks if c.status == FAIL_STATUS]
    warns = [c for c in checks if c.status == WARN_STATUS]
    lines.append("")
    lines.append("== Kết quả ==")
    if fails:
        lines.append(
            f"{_MARKS[FAIL_STATUS]} {len(fails)} thư viện bắt buộc không nạp được: "
            + ", ".join(c.name for c in fails)
            + "."
        )
        if is_frozen:
            lines.append(
                "   Hãy tải lại MayValorant.exe bản mới nhất từ GitHub Releases. "
                "Nếu vẫn lỗi, gửi toàn bộ đoạn này (hoặc ảnh chụp) khi báo lỗi."
            )
        else:
            lines.append('   Chạy: pip install -e ".[windows,bundle]" rồi kiểm tra lại.')
    elif warns:
        lines.append(f"{_MARKS[OK_STATUS]} Mọi thư viện bắt buộc đều nạp được.")
        lines.append(
            f"{_MARKS[WARN_STATUS]} {len(warns)} thư viện tùy chọn chưa nạp được "
            "(không chặn app)."
        )
    else:
        lines.append(f"{_MARKS[OK_STATUS]} Mọi thư viện đều nạp được.")
    return "\n".join(lines)
