"""Chụp đúng 1 khung hình màn hình và nén JPEG trong bộ nhớ.

- Chính: DXcam (DXGI Desktop Duplication, BGRA, không cần OpenCV).
- Dự phòng: mss (GDI BitBlt) nếu DXcam thiếu/lỗi/ảnh đen.
- Ảnh chỉ nằm trong RAM, không ghi file, không ghi log.
"""

from __future__ import annotations

import atexit
import io
import threading
import time
from dataclasses import dataclass
from typing import Callable, Mapping

import numpy as np

from vat import paths
from vat.deps import describe_import_failure

MIN_DIMENSION = 32
MIN_WIDTH = 320
MAX_WIDTH = 3840
MIN_QUALITY = 30
MAX_QUALITY = 95
BLANK_SAMPLE_STEP = 8

_BLACK_FRAME_MESSAGE = (
    "Ảnh chụp toàn màu đen/không có nội dung — game có thể đang Fullscreen "
    "độc quyền hoặc GPU chưa sẵn sàng; hãy để Windowed Fullscreen/Borderless."
)

# Raw layouts Pillow can decode directly without an intermediate RGB copy.
# (channels, Pillow raw-mode). RGBA is deliberately absent: Pillow's "RGBX"
# raw-mode does not drop alpha the same way `_to_rgb` does, and RGBA frames
# are not on the hot path.
_FAST_RAW_MODES: dict[str, tuple[int, str]] = {
    "bgra": (4, "BGRX"),
    "bgr": (3, "BGR"),
    "rgb": (3, "RGB"),
}


class CaptureError(RuntimeError):
    """Base error for on-demand screen capture."""


class CaptureDependencyError(CaptureError):
    """Necessary library (Pillow/dxcam/mss) is missing or broken."""


class CaptureUnavailable(CaptureError):
    """No usable screen/desktop/frame right now (headless, no frame, ...)."""


class BlackFrameError(CaptureUnavailable):
    """Frame is uniformly black/single-colour: exclusive fullscreen or GPU issue."""


@dataclass(frozen=True)
class RawFrame:
    pixels: np.ndarray
    color: str  # rgb | rgba | bgr | bgra | gray
    backend: str


@dataclass(frozen=True)
class ScreenFrame:
    jpeg: bytes
    width: int
    height: int
    backend: str


def _to_rgb(raw: RawFrame) -> np.ndarray:
    data = np.asarray(raw.pixels)
    if data.dtype != np.uint8:
        raise CaptureUnavailable(f"Ảnh chụp có kiểu dữ liệu lạ: {data.dtype}.")
    color = (raw.color or "").strip().lower()
    if data.ndim == 2 or (data.ndim == 3 and data.shape[2] == 1):
        rgb = np.repeat(data.reshape(data.shape[0], data.shape[1], 1), 3, axis=2)
    elif data.ndim == 3:
        channels = int(data.shape[2])
        if color == "bgra" and channels >= 4:
            rgb = data[..., [2, 1, 0]]
        elif color == "rgba" and channels >= 4:
            rgb = data[..., :3]
        elif color == "bgr" and channels >= 3:
            rgb = data[..., [2, 1, 0]]
        elif color == "rgb" and channels >= 3:
            rgb = data[..., :3]
        else:
            raise CaptureUnavailable(
                f"Định dạng ảnh không hỗ trợ (color={raw.color}, shape={data.shape})."
            )
    else:
        raise CaptureUnavailable(f"Ảnh chụp sai kích thước: shape={data.shape}.")
    height, width = int(rgb.shape[0]), int(rgb.shape[1])
    if height < MIN_DIMENSION or width < MIN_DIMENSION:
        raise CaptureUnavailable(f"Ảnh chụp quá nhỏ ({width}x{height}).")
    return np.ascontiguousarray(rgb)


def _fast_raw_buffer(raw: RawFrame) -> tuple[np.ndarray, str] | None:
    """Return (contiguous uint8 pixels, Pillow raw-mode) for a zero-copy decode.

    Validation errors match `_to_rgb` exactly. Returns None when the frame needs
    the generic path (grayscale, RGBA, unusual channel counts/shapes).
    """
    data = np.asarray(raw.pixels)
    if data.dtype != np.uint8:
        raise CaptureUnavailable(f"Ảnh chụp có kiểu dữ liệu lạ: {data.dtype}.")
    color = (raw.color or "").strip().lower()
    if data.ndim != 3:
        return None
    spec = _FAST_RAW_MODES.get(color)
    if spec is None:
        return None
    channels, rawmode = spec
    if int(data.shape[2]) != channels:
        return None
    height, width = int(data.shape[0]), int(data.shape[1])
    if height < MIN_DIMENSION or width < MIN_DIMENSION:
        raise CaptureUnavailable(f"Ảnh chụp quá nhỏ ({width}x{height}).")
    if not data.flags["C_CONTIGUOUS"]:
        data = np.ascontiguousarray(data)
    return data, rawmode


def _prepare_frame(raw: RawFrame, image_module) -> tuple[object, np.ndarray]:
    """Build a PIL image plus an RGB view (for the blank check) from a raw frame."""
    fast = _fast_raw_buffer(raw)
    if fast is not None:
        data, rawmode = fast
        height, width = int(data.shape[0]), int(data.shape[1])
        if rawmode in ("BGRX", "BGR"):
            rgb_view = data[..., 2::-1]
        else:
            rgb_view = data[..., :3]
        image = image_module.frombuffer(
            "RGB", (width, height), data, "raw", rawmode, 0, 1
        )
        return image, rgb_view
    rgb = _to_rgb(raw)
    return image_module.fromarray(rgb), rgb


def _looks_blank(rgb: np.ndarray) -> bool:
    """True for an all-black or single-colour frame (exclusive fullscreen/GPU issue)."""
    # Check a subsample: a full 1920x1080 float pass costs ~50 ms, while 1/64 of
    # the pixels still catches a black/uniform desktop reliably.
    sample = rgb[::BLANK_SAMPLE_STEP, ::BLANK_SAMPLE_STEP]
    lum = (
        sample[..., 0].astype(np.float32) * 0.299
        + sample[..., 1].astype(np.float32) * 0.587
        + sample[..., 2].astype(np.float32) * 0.114
    )
    mean = float(lum.mean())
    std = float(lum.std())
    return mean < 2.0 or std < 1.0


def encode_screen_frame(
    raw: RawFrame, *, max_width: int = 1280, quality: int = 80
) -> ScreenFrame:
    """Downscale (keeping aspect ratio) + JPEG-encode a raw frame in memory."""
    try:
        from PIL import Image
    except Exception as exc:  # noqa: BLE001 - report as dependency, never crash
        raise CaptureDependencyError(
            describe_import_failure(
                "Pillow",
                exc,
                purpose="xử lý ảnh màn hình",
                install_hint="pip install pillow",
                frozen_hint="Bản .exe thiếu hoặc không nạp được Pillow để xử lý ảnh màn hình",
            )
        ) from exc

    try:
        image, rgb_view = _prepare_frame(raw, Image)
    except CaptureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CaptureUnavailable(f"Không xử lý được ảnh màn hình: {exc}") from exc
    if _looks_blank(rgb_view):
        raise BlackFrameError(_BLACK_FRAME_MESSAGE)

    try:
        width_limit = max(MIN_WIDTH, min(MAX_WIDTH, int(max_width or 1280)))
        q = max(MIN_QUALITY, min(MAX_QUALITY, int(quality or 80)))
        if image.width > width_limit:
            new_height = max(1, round(image.height * width_limit / image.width))
            # BOX is ~2x faster than LANCZOS and plenty for vision models.
            resampling = getattr(getattr(Image, "Resampling", Image), "BOX")
            image = image.resize((width_limit, new_height), resampling)
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=q)
        jpeg = buf.getvalue()
        if not jpeg:
            raise CaptureUnavailable("Nén JPEG thất bại (ảnh rỗng).")
        return ScreenFrame(
            jpeg=jpeg, width=image.width, height=image.height, backend=raw.backend
        )
    except CaptureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CaptureUnavailable(f"Không xử lý được ảnh màn hình: {exc}") from exc


# Persistent capture handles. Creating a DXGI duplication or mss context costs
# tens of milliseconds per call; keeping one handle alive makes repeated scans
# (and the agent screen loop) much faster. A failed grab drops the handle so
# the next call re-creates it.
_handle_lock = threading.Lock()
_dxcam_camera = None
_mss_session = None
_handles_atexit = False


def _ensure_atexit() -> None:
    global _handles_atexit
    if _handles_atexit:
        return
    _handles_atexit = True
    atexit.register(_close_capture_handles)


def _close_capture_handles() -> None:
    """Release the persistent DXcam/mss handles (safe to call repeatedly)."""
    global _dxcam_camera, _mss_session
    with _handle_lock:
        camera, _dxcam_camera = _dxcam_camera, None
        session, _mss_session = _mss_session, None
    if camera is not None:
        try:
            camera.release()
        except Exception:  # noqa: BLE001 - best effort cleanup
            pass
    if session is not None:
        try:
            session.close()
        except Exception:  # noqa: BLE001 - best effort cleanup
            pass


def _drop_dxcam_camera() -> None:
    global _dxcam_camera
    with _handle_lock:
        camera, _dxcam_camera = _dxcam_camera, None
    if camera is not None:
        try:
            camera.release()
        except Exception:  # noqa: BLE001 - best effort cleanup
            pass


def _drop_mss_session() -> None:
    global _mss_session
    with _handle_lock:
        session, _mss_session = _mss_session, None
    if session is not None:
        try:
            session.close()
        except Exception:  # noqa: BLE001 - best effort cleanup
            pass


def _grab_dxcam() -> RawFrame:
    global _dxcam_camera
    try:
        import dxcam
    except ImportError as exc:
        raise CaptureDependencyError(
            describe_import_failure(
                "dxcam",
                exc,
                purpose="chụp màn hình DXGI",
                install_hint='pip install -e ".[vision]"',
                frozen_hint="Bản .exe thiếu hoặc không nạp được dxcam để chụp màn hình",
            )
        ) from exc
    except Exception as exc:  # noqa: BLE001 - DXGI init can fail on headless/VM
        raise CaptureUnavailable(f"DXcam không khởi tạo được: {exc}") from exc

    _ensure_atexit()
    try:
        with _handle_lock:
            if _dxcam_camera is None:
                # BGRA + numpy processor: no OpenCV needed (wheel includes Cython kernels).
                _dxcam_camera = dxcam.create(
                    output_color="BGRA", processor_backend="numpy"
                )
            camera = _dxcam_camera
            try:
                frame = camera.grab()
                tries = 0
                while frame is None and tries < 8:
                    time.sleep(0.02)
                    frame = camera.grab()
                    tries += 1
            except Exception as exc:  # noqa: BLE001
                raise CaptureUnavailable(f"DXcam không chụp được: {exc}") from exc
    except CaptureUnavailable:
        _drop_dxcam_camera()
        raise
    except Exception as exc:  # noqa: BLE001 - create() failed
        raise CaptureUnavailable(f"DXcam không khởi tạo được: {exc}") from exc

    if frame is None:
        raise CaptureUnavailable("DXcam không trả về khung hình nào.")
    pixels = np.asarray(frame)
    if not pixels.flags["OWNDATA"]:
        # Zero-copy view: copy before releasing the handle lock so a later grab
        # cannot overwrite pixels we are still encoding.
        pixels = np.array(pixels, copy=True, order="C")
    return RawFrame(pixels=pixels, color="bgra", backend="dxcam")


def _grab_mss() -> RawFrame:
    global _mss_session
    try:
        import mss
    except ImportError as exc:
        raise CaptureDependencyError(
            describe_import_failure(
                "mss",
                exc,
                purpose="chụp màn hình dự phòng",
                install_hint='pip install -e ".[vision]"',
                frozen_hint="Bản .exe thiếu hoặc không nạp được mss để chụp màn hình",
            )
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise CaptureUnavailable(f"mss không khởi tạo được: {exc}") from exc

    _ensure_atexit()
    try:
        with _handle_lock:
            if _mss_session is None:
                _mss_session = mss.MSS()
            session = _mss_session
            monitors = session.monitors
            monitor = monitors[1] if len(monitors) > 1 else monitors[0]
            shot = session.grab(monitor)
            pixels = np.asarray(shot)
    except Exception as exc:  # noqa: BLE001 - headless Linux/Windows session 0
        _drop_mss_session()
        raise CaptureUnavailable(f"mss không chụp được màn hình: {exc}") from exc
    # mss returns BGRA bytes; color order handled by _to_rgb.
    return RawFrame(pixels=pixels, color="bgra", backend="mss")


_GRABBERS: dict[str, Callable[[], RawFrame]] = {
    "dxcam": _grab_dxcam,
    "mss": _grab_mss,
}


def capture_screen_jpeg(
    *,
    max_width: int = 1280,
    quality: int = 80,
    backend: str = "auto",
    grabbers: Mapping[str, Callable[[], RawFrame]] | None = None,
) -> ScreenFrame:
    """Capture one frame (DXcam → mss) and return an in-memory JPEG.

    `grabbers` is injectable for tests; production uses `_GRABBERS`.
    """
    table: Mapping[str, Callable[[], RawFrame]] = _GRABBERS if grabbers is None else grabbers
    choice = (backend or "auto").strip().lower()
    if choice == "auto":
        order = ["dxcam", "mss"]
    elif choice in table or choice in _GRABBERS:
        order = [choice]
    else:
        raise CaptureDependencyError(
            f"Backend chụp màn hình không hợp lệ: {backend!r} (dùng auto, dxcam, mss)."
        )

    errors: list[tuple[str, CaptureError]] = []
    for name in order:
        grab = table.get(name)
        if grab is None:
            errors.append((name, CaptureDependencyError(f"Không có backend {name}.")))
            continue
        try:
            raw = grab()
            return encode_screen_frame(raw, max_width=max_width, quality=quality)
        except CaptureError as exc:
            errors.append((name, exc))
        except Exception as exc:  # noqa: BLE001 - one backend failing falls through
            errors.append((name, CaptureUnavailable(f"{name} lỗi: {exc}")))

    if any(isinstance(err, BlackFrameError) for _, err in errors):
        raise BlackFrameError(
            "Ảnh chụp toàn màu đen/không có nội dung — game có thể đang Fullscreen "
            "độc quyền hoặc GPU chưa sẵn sàng; hãy để Windowed Fullscreen/Borderless."
        )
    detail = "; ".join(f"{name}: {err}" for name, err in errors)
    if errors and all(isinstance(err, CaptureDependencyError) for _, err in errors):
        prefix = (
            "Bản .exe thiếu hoặc không nạp được thành phần chụp màn hình"
            if paths.is_frozen()
            else "Thiếu thư viện chụp màn hình"
        )
        tail = (
            " Hãy tải lại MayValorant.exe; nếu vẫn lỗi, chạy "
            "MayValorant.exe --check-libs trong cmd."
            if paths.is_frozen()
            else ""
        )
        raise CaptureDependencyError(f"{prefix} ({detail}).{tail}")
    raise CaptureUnavailable(
        "Không chụp được màn hình — cần Windows có desktop và game để Windowed "
        f"Fullscreen/Borderless ({detail})."
    )
