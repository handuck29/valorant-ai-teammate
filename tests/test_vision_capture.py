"""Chụp 1 ảnh màn hình trong RAM: xử lý màu, resize/JPEG, fallback, ảnh đen."""

import io
import sys
import types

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


def _reset_capture_handles():
    from vat.vision.capture import _close_capture_handles

    _close_capture_handles()


@pytest.fixture(autouse=True)
def _clean_handles():
    _reset_capture_handles()
    yield
    _reset_capture_handles()


def test_prepare_frame_fast_paths_match_to_rgb():
    from PIL import Image
    from vat.vision.capture import _prepare_frame

    rng = np.random.default_rng(3)
    cases = [
        ("bgra", rng.integers(0, 256, (40, 50, 4), dtype=np.uint8)),
        ("bgr", rng.integers(0, 256, (40, 50, 3), dtype=np.uint8)),
        ("rgb", rng.integers(0, 256, (40, 50, 3), dtype=np.uint8)),
        ("rgba", rng.integers(0, 256, (40, 50, 4), dtype=np.uint8)),
        ("cmyk", rng.integers(0, 256, (40, 50, 3), dtype=np.uint8)),
    ]
    for color, pixels in cases:
        raw = RawFrame(pixels, color, "x")
        try:
            expected = _to_rgb(raw)
        except Exception as exc:
            with pytest.raises(type(exc)):
                _prepare_frame(raw, Image)
            continue
        image, view = _prepare_frame(raw, Image)
        assert np.array_equal(np.asarray(image), expected)
        assert np.array_equal(view, expected)
        # Non-contiguous views must still decode (contiguous copy fallback).
        wide = np.zeros(
            (pixels.shape[0], pixels.shape[1] * 2, pixels.shape[2]), dtype=np.uint8
        )
        wide[:, ::2] = pixels
        non_contig_pixels = wide[:, ::2]
        assert not non_contig_pixels.flags["C_CONTIGUOUS"]
        non_contig = RawFrame(non_contig_pixels, color, "x")
        image2, view2 = _prepare_frame(non_contig, Image)
        assert np.array_equal(np.asarray(image2), expected)
        assert np.array_equal(view2, expected)


def test_encode_handles_non_contiguous_bgra():
    frame_pixels = _gradient_bgra(h=120, w=160)
    wide = np.zeros((120, 320, 4), dtype=np.uint8)
    wide[:, ::2] = frame_pixels
    view = wide[:, ::2]  # non-contiguous
    assert not view.flags["C_CONTIGUOUS"]
    frame = encode_screen_frame(RawFrame(view, "bgra", "dxcam"), max_width=1280)
    assert (frame.width, frame.height) == (160, 120)
    assert frame.jpeg[:2] == b"\xff\xd8"


class _FakeCamera:
    def __init__(self, frames=None, error=None):
        self.frames = list(frames) if frames is not None else [None]
        self.error = error
        self.grab_calls = 0
        self.released = 0

    def grab(self):
        self.grab_calls += 1
        if self.error is not None:
            raise self.error
        if len(self.frames) > 1:
            return self.frames.pop(0)
        return self.frames[0]

    def release(self):
        self.released += 1


def _install_fake_dxcam(monkeypatch, cameras):
    module = types.ModuleType("dxcam")
    created = []

    def create(**kwargs):
        created.append(kwargs)
        camera = cameras.pop(0)
        return camera

    module.create = create
    monkeypatch.setitem(sys.modules, "dxcam", module)
    return created


def test_dxcam_reuses_persistent_camera_and_closes(monkeypatch):
    frame = _gradient_bgra()
    camera = _FakeCamera([frame])
    created = _install_fake_dxcam(monkeypatch, [camera])

    from vat.vision.capture import _grab_dxcam, _handle_lock

    first = _grab_dxcam()
    second = _grab_dxcam()
    assert len(created) == 1
    assert created[0] == {"output_color": "BGRA", "processor_backend": "numpy"}
    assert camera.grab_calls == 2
    assert camera.released == 0
    assert first.pixels[0, 0].tolist() == frame[0, 0].tolist()
    assert second.backend == "dxcam"
    _reset_capture_handles()
    assert camera.released == 1
    _reset_capture_handles()  # idempotent
    assert camera.released == 1
    assert _handle_lock is not None


def test_dxcam_copies_zero_copy_views_before_release(monkeypatch):
    shared = _gradient_bgra(h=64, w=64)

    class _ViewCamera(_FakeCamera):
        def grab(self):
            self.grab_calls += 1
            shared[:] = 7
            shared[..., 3] = 255
            return shared.view()

    camera = _ViewCamera()
    created = _install_fake_dxcam(monkeypatch, [camera])

    from vat.vision.capture import _grab_dxcam

    raw = _grab_dxcam()
    assert len(created) == 1
    assert raw.pixels.flags["OWNDATA"]
    shared[:] = 99
    assert int(raw.pixels[0, 0, 0]) == 7
    assert int(raw.pixels[0, 0, 3]) == 255


def test_dxcam_retries_none_frames_with_sleep(monkeypatch):
    frame = _gradient_bgra()
    camera = _FakeCamera([None, None, frame])
    _install_fake_dxcam(monkeypatch, [camera])
    sleeps = []
    monkeypatch.setattr("vat.vision.capture.time.sleep", lambda s: sleeps.append(s))

    from vat.vision.capture import _grab_dxcam

    raw = _grab_dxcam()
    assert camera.grab_calls == 3
    assert sleeps == [0.02, 0.02]
    assert raw.backend == "dxcam"


def test_dxcam_no_frame_after_retries_keeps_camera(monkeypatch):
    camera = _FakeCamera([None])
    created = _install_fake_dxcam(monkeypatch, [camera])
    monkeypatch.setattr("vat.vision.capture.time.sleep", lambda s: None)

    from vat.vision.capture import _grab_dxcam

    with pytest.raises(CaptureUnavailable, match="không trả về khung hình"):
        _grab_dxcam()
    assert camera.grab_calls == 9
    assert camera.released == 0 and len(created) == 1
    # Next call still uses the same camera.
    camera.frames = [_gradient_bgra()]
    assert _grab_dxcam().backend == "dxcam"
    assert len(created) == 1


def test_dxcam_grab_failure_drops_handle_and_recreates(monkeypatch):
    broken = _FakeCamera(error=RuntimeError("lost device"))
    good = _FakeCamera([_gradient_bgra()])
    created = _install_fake_dxcam(monkeypatch, [broken, good])

    from vat.vision.capture import _grab_dxcam

    with pytest.raises(CaptureUnavailable, match="không chụp được"):
        _grab_dxcam()
    assert broken.released == 1
    raw = _grab_dxcam()
    assert raw.backend == "dxcam"
    assert len(created) == 2


def test_dxcam_create_failure_is_retried(monkeypatch):
    module = types.ModuleType("dxcam")
    attempts = {"n": 0}
    good = _FakeCamera([_gradient_bgra()])

    def create(**kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("DXGI init failed")
        return good

    module.create = create
    monkeypatch.setitem(sys.modules, "dxcam", module)

    from vat.vision.capture import _grab_dxcam

    with pytest.raises(CaptureUnavailable, match="khởi tạo"):
        _grab_dxcam()
    assert _grab_dxcam().backend == "dxcam"
    assert attempts["n"] == 2


class _FakeMssSession:
    def __init__(self, *, monitors=None, frame=None, error=None):
        self.monitors = monitors or [
            {"left": 0, "top": 0, "width": 400, "height": 300},
            {"left": 0, "top": 0, "width": 80, "height": 60},
        ]
        self.frame = frame if frame is not None else _gradient_bgra()
        self.error = error
        self.grabbed = []
        self.closed = 0

    def grab(self, monitor):
        self.grabbed.append(monitor)
        if self.error is not None:
            raise self.error
        return self.frame

    def close(self):
        self.closed += 1


def _install_fake_mss(monkeypatch, sessions):
    module = types.ModuleType("mss")
    created = []

    def factory():
        session = sessions.pop(0)
        created.append(session)
        return session

    module.MSS = factory
    monkeypatch.setitem(sys.modules, "mss", module)
    return created


def test_mss_reuses_persistent_session_and_closes(monkeypatch):
    session = _FakeMssSession()
    created = _install_fake_mss(monkeypatch, [session])

    from vat.vision.capture import _grab_mss

    first = _grab_mss()
    second = _grab_mss()
    assert len(created) == 1
    assert first.backend == "mss" and second.backend == "mss"
    assert session.grabbed == [session.monitors[1], session.monitors[1]]
    assert np.array_equal(first.pixels, session.frame)
    assert session.closed == 0
    _reset_capture_handles()
    assert session.closed == 1


def test_mss_uses_primary_monitor_when_only_one_entry(monkeypatch):
    primary = {"left": 0, "top": 0, "width": 80, "height": 60}
    session = _FakeMssSession(monitors=[primary])
    _install_fake_mss(monkeypatch, [session])

    from vat.vision.capture import _grab_mss

    _grab_mss()
    assert session.grabbed == [primary]


def test_mss_failure_closes_session_and_recreates(monkeypatch):
    bad = _FakeMssSession(error=RuntimeError("desktop unavailable"))
    good = _FakeMssSession()
    created = _install_fake_mss(monkeypatch, [bad, good])

    from vat.vision.capture import _grab_mss

    with pytest.raises(CaptureUnavailable, match="mss không chụp được màn hình"):
        _grab_mss()
    assert bad.closed == 1
    assert _grab_mss().backend == "mss"
    assert len(created) == 2


def test_mss_create_failure_is_retried(monkeypatch):
    module = types.ModuleType("mss")
    tries = {"n": 0}
    good = _FakeMssSession()

    def factory():
        tries["n"] += 1
        if tries["n"] == 1:
            raise RuntimeError("no display")
        return good

    module.MSS = factory
    monkeypatch.setitem(sys.modules, "mss", module)

    from vat.vision.capture import _grab_mss

    with pytest.raises(CaptureUnavailable, match="mss không chụp được màn hình"):
        _grab_mss()
    assert _grab_mss().backend == "mss"
    assert tries["n"] == 2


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
