"""Kiểm tra môi trường chạy May: thiết bị âm thanh, VB-Cable, API.

Dùng được cả khi đóng gói .exe (không phụ thuộc thư mục scripts/):

    python -m vat --check
    python -m vat.setup_check
"""

from __future__ import annotations

import argparse
import importlib
import sys
import wave
from pathlib import Path

from vat import paths
from vat.audio.devices import (
    audio_backend_error,
    find_cable_input,
    find_cable_output,
    list_input_devices,
    list_output_devices,
)
from vat.config import load_config
from vat.deps import describe_import_failure
from vat.providers.openai_compat import OpenAICompatProvider

OK = "[ok]"
FAIL = "[x]"


def _line(ok: bool, msg: str) -> None:
    print(f"{OK if ok else FAIL} {msg}")


def _probe_api(cfg) -> tuple[bool, str]:
    try:
        provider = OpenAICompatProvider(
            cfg.api.base_url,
            cfg.api.api_key,
            chat_model=cfg.api.chat_model,
            stt_model=cfg.api.stt_model,
            tts_model=cfg.api.tts_model,
            timeout_s=min(cfg.api.timeout_s, 10.0),
        )
        status = provider.check()
    except Exception as exc:  # noqa: BLE001 - report, never crash the check
        return False, str(exc)

    _line(status.chat, f"Chat ({cfg.api.base_url}): {status.detail}")
    if status.stt:
        stt_detail = "có"
    elif paths.is_frozen():
        stt_detail = (
            "không — bản .exe không kèm faster-whisper; hãy dùng provider có "
            "/audio/transcriptions (vd OpenAI, Groq)"
        )
    else:
        stt_detail = "không — sẽ dùng faster-whisper cục bộ (nếu đã cài)"
    _line(status.stt, "STT endpoint: " + stt_detail)
    if status.tts:
        tts_detail = "có"
    else:
        tts_detail = "không — sẽ dùng edge-tts miễn phí (bản .exe đã kèm sẵn)"
    _line(status.tts, "TTS endpoint: " + tts_detail)
    if not status.chat:
        print("   Kiểm tra Base URL + API key (đã lưu chưa?) và mạng.")
    if paths.is_frozen() and status.chat and not status.stt:
        print(
            "   Bản .exe không nghe được nếu provider thiếu STT: hãy dùng provider có "
            "/audio/transcriptions (vd OpenAI, Groq)."
        )
        return False, status.detail
    return status.chat, status.detail


def _record_loopback(seconds: float, out_path: Path) -> bool:
    try:
        import numpy as np
        import pyaudiowpatch as pyaudio
    except Exception as exc:
        _line(
            False,
            "Không ghi được loopback: "
            + describe_import_failure(
                "PyAudioWPatch (WASAPI loopback)",
                exc,
                purpose="thu âm thanh game",
                install_hint="pip install PyAudioWPatch (chỉ có trên Windows)",
                frozen_hint=(
                    "Bản .exe thiếu hoặc không nạp được PyAudioWPatch "
                    "để thu âm thanh game"
                ),
            ),
        )
        return False
    try:
        pa = pyaudio.PyAudio()
        dev = pa.get_default_wasapi_loopback()
        rate = int(dev["defaultSampleRate"])
        ch = int(dev["maxInputChannels"])
        frames = int(rate * seconds)
        stream = pa.open(
            format=pyaudio.paFloat32,
            channels=ch,
            rate=rate,
            input=True,
            input_device_index=dev["index"],
            frames_per_buffer=1024,
        )
        chunks = []
        got = 0
        while got < frames:
            data = stream.read(1024, exception_on_overflow=False)
            raw = np.frombuffer(data, dtype=np.float32)
            if ch > 1:
                # WASAPI loopback is interleaved (L R L R…); downmix to mono.
                usable = (raw.size // ch) * ch
                raw = raw[:usable].reshape(-1, ch).mean(axis=1)
            chunks.append(raw)
            got += raw.size
        stream.stop_stream()
        stream.close()
        pa.terminate()
        audio = np.concatenate(chunks)[:frames].astype(np.float32)
        peak = float(np.abs(audio).max()) if audio.size else 0.0
        pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
        with wave.open(str(out_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(pcm16.tobytes())
        _line(True, f"Đã ghi {seconds}s loopback ({rate} Hz, {ch} kênh) → {out_path} (đỉnh {peak:.2f})")
        print("   Mở file đó nghe thử: nếu nghe được nhạc/tiếng game là loopback đúng.")
        return True
    except Exception as exc:  # noqa: BLE001 - report, never crash the check
        _line(False, f"Ghi loopback thất bại: {exc}")
        return False


def _probe_screen(cfg) -> None:
    """Report screen-capture prerequisites without failing the main check."""
    print("\n== Xem màn hình on-demand (thử nghiệm) ==")
    for module, label, required in (
        ("PIL", "Pillow (xử lý ảnh)", True),
        ("mss", "mss (chụp dự phòng)", False),
        ("dxcam", "dxcam (DXGI, chính)", False),
    ):
        try:
            mod = importlib.import_module(module)
            version = getattr(mod, "__version__", "")
            _line(True, f"{label}: có{(' ' + str(version)) if version else ''}")
        except Exception as exc:  # noqa: BLE001 - missing/broken optional module
            if required:
                _line(
                    False,
                    f"{label}: "
                    + describe_import_failure(
                        label.split(" ", 1)[0],
                        exc,
                        purpose="xử lý ảnh màn hình",
                        install_hint='pip install -e ".[vision]"',
                        frozen_hint=(
                            "Bản .exe thiếu hoặc không nạp được Pillow "
                            "để xử lý ảnh màn hình"
                        ),
                    ),
                )
            else:
                _line(True, f"{label}: chưa có (tùy chọn, dùng backend còn lại)")
    if cfg.vision.enabled:
        model = cfg.vision.model or "(dùng model chat — phải có vision)"
        _line(
            True,
            f"Xem màn hình đang bật — model: {model}, detail={cfg.vision.detail}, "
            f"tối đa {cfg.vision.max_per_match} lần/trận.",
        )
        print("   Game để Windowed Fullscreen/Borderless. Chụp thử: MayValorant.exe --check-screen")
    else:
        _line(True, "Xem màn hình đang tắt (mặc định — bật trong dashboard nếu muốn dùng).")
    print("   Ảnh chỉ nằm trong RAM, gửi API khi bạn gọi; không tự chụp/callout. Tự chịu rủi ro Riot/Vanguard.")


def _probe_ptt(cfg, *, platform: str | None = None) -> None:
    """Report auto-PTT status; it is off by default and Windows-only."""
    print("\n== Tự giữ phím PTT (thử nghiệm) ==")
    if not cfg.ptt.enabled:
        _line(True, "Tự giữ phím PTT đang tắt (mặc định — an toàn nhất).")
        print("   Team Voice Chat là PTT-only (mặc định V); Party có thể đặt Voice Activity.")
        return
    if (platform or sys.platform) != "win32":
        _line(False, "Tự giữ phím PTT chỉ hoạt động trên Windows.")
        return
    _line(
        True,
        f"Tự giữ phím PTT đang bật — phím {cfg.ptt.key}, giữ tối đa "
        f"{cfg.ptt.max_hold_s:.0f}s, nhả trễ {cfg.ptt.tail_ms}ms.",
    )
    print("   Chỉ gửi phím khi May đang nói và VALORANT foreground; tự nhả khi xong/cắt lời/lỗi/quá hạn.")
    print("   Cảnh báo: gửi phím tự động vào game là vùng xám chính sách Riot — tự chịu rủi ro.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kiểm tra môi trường May")
    parser.add_argument("--config", default=None)
    parser.add_argument("--skip-loopback", action="store_true")
    args = parser.parse_args(argv)

    cfg = load_config(Path(args.config) if args.config else None)
    all_ok = True

    print("== Thiết bị âm thanh ==")
    inputs = list_input_devices()
    outputs = list_output_devices()
    if not inputs and not outputs:
        reason = audio_backend_error()
        if reason:
            _line(False, f"Không đọc được thiết bị âm thanh: {reason}")
        elif paths.is_frozen():
            _line(False, "Không đọc được thiết bị âm thanh — kiểm tra micro/tai nghe hoặc chạy --check-libs.")
        else:
            _line(False, "Không đọc được thiết bị âm thanh (thiếu sounddevice hoặc không chạy trên Windows).")
            _line(False, "Cài: pip install sounddevice  — rồi chạy lại trong venv trên PC.")
        all_ok = False
    else:
        _line(True, f"Thấy {len(inputs)} thiết bị vào, {len(outputs)} thiết bị ra")
        cable_in = find_cable_input(outputs) or find_cable_input(inputs)
        cable_out = find_cable_output(inputs) or find_cable_output(outputs)
        cable_ok = bool(cable_in) and bool(cable_out)
        mode = (cfg.audio.output_mode or "auto").strip().lower()
        if cable_ok:
            _line(True, f"CABLE Input: {cable_in}")
            _line(True, f"CABLE Output: {cable_out}")
        elif mode == "cable":
            all_ok = False
            _line(False, f"CABLE Input: {cable_in or 'KHÔNG THẤY — cài VB-Audio Virtual Cable'}")
            _line(False, f"CABLE Output: {cable_out or 'KHÔNG THẤY — cài VB-Audio Virtual Cable'}")
            print("   Tải tại https://vb-audio.com/Cable/ , cài (cần quyền admin), khởi động lại máy.")
        else:
            _line(
                True,
                "Chưa có VB-Cable — sẽ chạy chế độ tai nghe (quán net): May nói vào tai bạn, "
                "đồng đội KHÔNG nghe. Muốn May nói vào voice chat: cài VB-Cable (cần admin).",
            )
        mic = [d for d in inputs if "cable" not in d.lower()]
        _line(bool(mic), f"Mic thật: {mic[0] if mic else 'không thấy — kiểm tra micro'}")
        all_ok &= bool(mic)

    print("\n== API ==")
    api_ok, _detail = _probe_api(cfg)
    all_ok &= api_ok

    _probe_screen(cfg)
    _probe_ptt(cfg)

    print("\n== Ghi thử loopback ==")
    if args.skip_loopback or (not inputs and not outputs):
        _line(True, "Bỏ qua ghi thử loopback.")
    else:
        _record_loopback(3.0, Path("loopback_test.wav"))

    print("\n== Kết quả ==")
    if all_ok:
        if paths.is_frozen():
            print(f"{OK} Mọi thứ sẵn sàng. Mở MayValorant.exe để chơi.")
        else:
            print(f"{OK} Mọi thứ sẵn sàng. Chạy: python -m vat")
        return 0
    print(f"{FAIL} Còn mục chưa đạt — xem hướng dẫn ở trên.")
    if paths.is_frozen():
        print("   Chạy thêm: MayValorant.exe --check-libs (trong cmd) để kiểm tra thư viện đi kèm.")
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
