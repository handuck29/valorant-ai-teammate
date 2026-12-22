"""Chụp 1 ảnh màn hình trong RAM: xử lý màu, resize/JPEG, fallback, ảnh đen."""

import io

import numpy as np
import pytest
from PIL import Image

from vat.vision.capture import (
    BlackFrameError,
    CaptureDependencyError,
    CaptureUnavailable,
    RawFrame,
    capture_screen_jpeg,
    encode_screen_frame,
)
from vat.vision.capture import _to_rgb


def _gradient_bgra(h=60, w=80):
    y, x = np.mgrid[0:h, 0:w]
    bgra = np.zeros((h, w, 4), dtype=np.uint8)
    bgra[..., 0] = (x * 3) % 256
    bgra[..., 1] = (y * 4) % 256
    bgra[..., 2] = 120
    bgra[..., 3] = 255
    return bgra


def _jpeg_size(jpeg: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(jpeg)) as img:
        return img.size


def test_to_rgb_swaps_bgra_channels():
    data = np.zeros((40, 40, 4), dtype=np.uint8)
    data[..., 0] = 10  # B
    data[..., 1] = 20  # G
    data[..., 2] = 30  # R
    data[..., 3] = 255
    rgb = _to_rgb(RawFrame(pixels=data, color="bgra", backend="dxcam"))
    assert rgb[0, 0].tolist() == [30, 20, 10]


def test_to_rgb_handles_all_supported_orders():
    pixel = np.zeros((40, 40, 4), dtype=np.uint8)
    pixel[..., :] = [10, 20, 30, 255]
    red_green_blue = [30, 20, 10]
    assert _to_rgb(RawFrame(pixel, "bgra", "x"))[0, 0].tolist() == red_green_blue
    assert _to_rgb(RawFrame(pixel, "rgba", "x"))[0, 0].tolist() == [10, 20, 30]
    assert _to_rgb(RawFrame(pixel, "bgr", "x"))[0, 0].tolist() == red_green_blue
    assert _to_rgb(RawFrame(pixel, "rgb", "x"))[0, 0].tolist() == [10, 20, 30]


def test_to_rgb_expands_grayscale_and_drops_alpha():
    gray = np.full((40, 40), 90, dtype=np.uint8)
    rgb = _to_rgb(RawFrame(gray, "gray", "x"))
    assert rgb.shape == (40, 40, 3)
    assert (rgb == 90).all()


def test_to_rgb_rejects_unknown_layouts():
    with pytest.raises(CaptureUnavailable):
        _to_rgb(RawFrame(np.zeros((40, 40, 4), np.uint8), "cmyk", "x"))
    with pytest.raises(CaptureUnavailable):
        _to_rgb(RawFrame(np.zeros((40, 40, 3), np.uint8), "bgra", "x"))
    with pytest.raises(CaptureUnavailable):
        _to_rgb(RawFrame(np.zeros((40,), np.uint8), "gray", "x"))


def test_to_rgb_rejects_tiny_and_non_u8_frames():
    with pytest.raises(CaptureUnavailable):
        _to_rgb(RawFrame(np.zeros((10, 40, 3), np.uint8), "rgb", "x"))
    with pytest.raises(CaptureUnavailable):
        _to_rgb(RawFrame(np.zeros((40, 40, 3), np.float32), "rgb", "x"))


def test_encode_returns_jpeg_in_memory():
    raw = RawFrame(_gradient_bgra(), "bgra", "dxcam")
    frame = encode_screen_frame(raw, max_width=1280, quality=80)
    assert frame.backend == "dxcam"
    assert (frame.width, frame.height) == (80, 60)
    assert frame.jpeg[:2] == b"\xff\xd8"
    assert _jpeg_size(frame.jpeg) == (80, 60)


def test_encode_downscales_keeping_aspect_ratio():
    raw = RawFrame(_gradient_bgra(h=400, w=800), "bgra", "dxcam")
    frame = encode_screen_frame(raw, max_width=400, quality=80)
    assert (frame.width, frame.height) == (400, 200)
    assert _jpeg_size(frame.jpeg) == (400, 200)


def test_encode_never_upscales():
    raw = RawFrame(_gradient_bgra(h=120, w=160), "bgra", "mss")
    frame = encode_screen_frame(raw, max_width=1280, quality=80)
    assert (frame.width, frame.height) == (160, 120)


def test_encode_clamps_width_and_quality():
    raw = RawFrame(_gradient_bgra(h=400, w=800), "bgra", "mss")
    frame = encode_screen_frame(raw, max_width=10, quality=1)
    assert frame.width == 320  # min width
    assert frame.jpeg[:2] == b"\xff\xd8"
    tiny = encode_screen_frame(
        RawFrame(_gradient_bgra(h=200, w=200), "bgra", "mss"), max_width=99999, quality=999
    )
    assert tiny.width == 200


@pytest.mark.parametrize("fill", [0, 255])
def test_uniform_frame_is_black_frame_error(fill):
    pixels = np.full((60, 80, 4), fill, dtype=np.uint8)
    with pytest.raises(BlackFrameError):
        encode_screen_frame(RawFrame(pixels, "bgra", "dxcam"))


def test_mostly_black_frame_is_black_frame_error():
    pixels = np.zeros((60, 80, 4), dtype=np.uint8)
    pixels[0, 0] = 20  # tiny logo, still effectively black
    with pytest.raises(BlackFrameError):
        encode_screen_frame(RawFrame(pixels, "bgra", "dxcam"))


def test_black_frame_error_is_a_capture_error():
    from vat.vision.capture import CaptureError

    assert issubclass(BlackFrameError, CaptureUnavailable)
    assert issubclass(CaptureUnavailable, CaptureError)


def _good_frame(backend="dxcam"):
    return RawFrame(_gradient_bgra(), "bgra", backend)


def test_auto_prefers_dxcam():
    calls = []

    def dx():
        calls.append("dxcam")
        return _good_frame("dxcam")

    def ms():
        calls.append("mss")
        return _good_frame("mss")

    frame = capture_screen_jpeg(grabbers={"dxcam": dx, "mss": ms})
    assert frame.backend == "dxcam" and calls == ["dxcam"]


def test_auto_falls_back_to_mss_when_dxcam_unavailable():
    calls = []

    def dx():
        calls.append("dxcam")
        raise CaptureUnavailable("DXGI lỗi")

    def ms():
        calls.append("mss")
        return _good_frame("mss")

    frame = capture_screen_jpeg(grabbers={"dxcam": dx, "mss": ms})
    assert frame.backend == "mss" and calls == ["dxcam", "mss"]


def test_auto_falls_back_when_dxcam_black():
    def dx():
        return RawFrame(np.zeros((60, 80, 4), np.uint8), "bgra", "dxcam")

    def ms():
        return _good_frame("mss")

    frame = capture_screen_jpeg(grabbers={"dxcam": dx, "mss": ms})
    assert frame.backend == "mss"


def test_auto_falls_back_when_dxcam_missing_dependency():
    def dx():
        raise CaptureDependencyError("Thiếu thư viện dxcam.")

    def ms():
        return _good_frame("mss")

    frame = capture_screen_jpeg(grabbers={"dxcam": dx, "mss": ms})
    assert frame.backend == "mss"


def test_explicit_backend_only_uses_that_backend():
    calls = []

    def dx():
        calls.append("dxcam")
        return _good_frame("dxcam")

    def ms():
        calls.append("mss")
        return _good_frame("mss")

    frame = capture_screen_jpeg(backend="mss", grabbers={"dxcam": dx, "mss": ms})
    assert frame.backend == "mss" and calls == ["mss"]


def test_invalid_backend_name_raises_dependency_error():
    with pytest.raises(CaptureDependencyError):
        capture_screen_jpeg(
            backend="caméra", grabbers={"dxcam": _good_frame, "mss": _good_frame}
        )


def test_all_backends_missing_raise_dependency_error():
    def bad():
        raise CaptureDependencyError("thiếu")

    with pytest.raises(CaptureDependencyError):
        capture_screen_jpeg(grabbers={"dxcam": bad, "mss": bad})


def test_unavailable_backends_raise_with_windows_hint():
    def bad():
        raise CaptureUnavailable("headless")

    with pytest.raises(CaptureUnavailable) as info:
        capture_screen_jpeg(grabbers={"dxcam": bad, "mss": bad})
    assert "Windowed Fullscreen" in str(info.value)


def test_mixed_dependency_and_unavailable_raises_unavailable():
    def dep():
        raise CaptureDependencyError("thiếu dxcam")

    def bad():
        raise CaptureUnavailable("mss lỗi")

    with pytest.raises(CaptureUnavailable):
        capture_screen_jpeg(grabbers={"dxcam": dep, "mss": bad})


def test_black_frames_from_all_backends_raise_black_frame_error():
    def black():
        return RawFrame(np.zeros((60, 80, 4), np.uint8), "bgra", "x")

    with pytest.raises(BlackFrameError):
        capture_screen_jpeg(grabbers={"dxcam": black, "mss": black})


def test_black_frame_survives_fallback_when_other_backend_missing():
    def dep():
        raise CaptureDependencyError("thiếu dxcam")

    def black():
        return RawFrame(np.zeros((60, 80, 4), np.uint8), "bgra", "mss")

    with pytest.raises(BlackFrameError):
        capture_screen_jpeg(grabbers={"dxcam": dep, "mss": black})


def test_unexpected_grabber_exception_falls_through():
    def boom():
        raise RuntimeError("driver crash")

    frame = capture_screen_jpeg(
        grabbers={"dxcam": boom, "mss": lambda: _good_frame("mss")}
    )
    assert frame.backend == "mss"


def test_grabber_receives_no_disk_output_and_frame_is_bytes():
    frame = capture_screen_jpeg(grabbers={"mss": _good_frame}, backend="mss")
    assert isinstance(frame.jpeg, bytes) and len(frame.jpeg) > 100
    assert frame.jpeg[:2] == b"\xff\xd8" and frame.jpeg[-2:] == b"\xff\xd9"


def test_public_exports():
    import vat.vision as vision

    for name in (
        "BlackFrameError",
        "CaptureDependencyError",
        "CaptureError",
        "CaptureUnavailable",
        "RawFrame",
        "ScreenFrame",
        "ScreenIntent",
        "VisionLimiter",
        "build_vision_messages",
        "capture_screen_jpeg",
        "detect_screen_intent",
        "encode_screen_frame",
    ):
        assert hasattr(vision, name)
