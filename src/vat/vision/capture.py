"""Chụp đúng 1 khung hình màn hình và nén JPEG trong bộ nhớ.

- Chính: DXcam (DXGI Desktop Duplication, BGRA, không cần OpenCV).
- Dự phòng: mss (GDI BitBlt) nếu DXcam thiếu/lỗi/ảnh đen.
- Ảnh chỉ nằm trong RAM, không ghi file, không ghi log.
"""

from __future__ import annotations

import io
import time
from dataclasses import dataclass
from typing import Callable, Mapping

import numpy as np

MIN_DIMENSION = 32
MIN_WIDTH = 320
MAX_WIDTH = 3840
MIN_QUALITY = 30
MAX_QUALITY = 95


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


def _looks_blank(rgb: np.ndarray) -> bool:
    """True for an all-black or single-colour frame (exclusive fullscreen/GPU issue)."""
    lum = (
        rgb[..., 0].astype(np.float32) * 0.299
        + rgb[..., 1].astype(np.float32) * 0.587
        + rgb[..., 2].astype(np.float32) * 0.114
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
            "Thiếu Pillow để xử lý ảnh màn hình. Cài: pip install pillow"
        ) from exc

    rgb = _to_rgb(raw)
    if _looks_blank(rgb):
        raise BlackFrameError(
            "Ảnh chụp toàn màu đen/không có nội dung — game có thể đang Fullscreen "
            "độc quyền hoặc GPU chưa sẵn sàng; hãy để Windowed Fullscreen/Borderless."
        )

    try:
        width_limit = max(MIN_WIDTH, min(MAX_WIDTH, int(max_width or 1280)))
        q = max(MIN_QUALITY, min(MAX_QUALITY, int(quality or 80)))
        image = Image.fromarray(rgb)
        if image.width > width_limit:
            new_height = max(1, round(image.height * width_limit / image.width))
            resampling = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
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


def _grab_dxcam() -> RawFrame:
    try:
        import dxcam
    except ModuleNotFoundError as exc:
        raise CaptureDependencyError("Thiếu thư viện dxcam.") from exc
    except Exception as exc:  # noqa: BLE001 - DXGI init can fail on headless/VM
        raise CaptureUnavailable(f"DXcam không khởi tạo được: {exc}") from exc

    camera = None
    try:
        # BGRA + numpy processor: no OpenCV needed (wheel includes Cython kernels).
        camera = dxcam.create(output_color="BGRA", processor_backend="numpy")
        frame = camera.grab()
        tries = 0
        while frame is None and tries < 8:
            time.sleep(0.02)
            frame = camera.grab()
            tries += 1
    except Exception as exc:  # noqa: BLE001
        raise CaptureUnavailable(f"DXcam không chụp được: {exc}") from exc
    finally:
        if camera is not None:
            try:
                camera.release()
            except Exception:  # noqa: BLE001 - best effort cleanup
                pass
    if frame is None:
        raise CaptureUnavailable("DXcam không trả về khung hình nào.")
    return RawFrame(pixels=np.asarray(frame), color="bgra", backend="dxcam")


def _grab_mss() -> RawFrame:
    try:
        import mss
    except ModuleNotFoundError as exc:
        raise CaptureDependencyError("Thiếu thư viện mss.") from exc
    except Exception as exc:  # noqa: BLE001
        raise CaptureUnavailable(f"mss không khởi tạo được: {exc}") from exc

    try:
        with mss.mss() as sct:
            monitors = sct.monitors
            monitor = monitors[1] if len(monitors) > 1 else monitors[0]
            shot = sct.grab(monitor)
            pixels = np.asarray(shot)
    except Exception as exc:  # noqa: BLE001 - headless Linux/Windows session 0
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
        raise CaptureDependencyError(f"Thiếu thư viện chụp màn hình ({detail}).")
    raise CaptureUnavailable(
        "Không chụp được màn hình — cần Windows có desktop và game để Windowed "
        f"Fullscreen/Borderless ({detail})."
    )
