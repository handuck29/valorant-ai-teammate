#!/usr/bin/env python3
"""Kiểm tra môi trường chạy May: thiết bị âm thanh, VB-Cable, API.

Chạy độc lập: python scripts/setup_check.py
Trên Windows: chạy trong venv đã cài `pip install -e .[windows]`.
"""

from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from vat.audio.devices import (  # noqa: E402
    find_cable_input,
    find_cable_output,
    list_input_devices,
    list_output_devices,
)
from vat.config import load_config  # noqa: E402
from vat.providers.openai_compat import OpenAICompatProvider  # noqa: E402

OK = "[ok]"
FAIL = "[x]"


def _line(ok: bool, msg: str) -> None:
    print(f"{OK if ok else FAIL} {msg}")


def _record_loopback(seconds: float, out_path: Path) -> bool:
    try:
        import numpy as np
        import pyaudiowpatch as pyaudio
    except Exception as exc:
        _line(False, f"Không ghi được loopback: thiếu thư viện ({exc})")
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
            chunks.append(np.frombuffer(data, dtype=np.float32))
            got += 1024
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
    except Exception as exc:
        _line(False, f"Ghi loopback thất bại: {exc}")
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kiểm tra môi trường May")
    parser.add_argument("--config", default=None)
    parser.add_argument("--skip-tts-probe", action="store_true")
    args = parser.parse_args(argv)

    cfg = load_config(Path(args.config) if args.config else None)
    all_ok = True

    print("== Thiết bị âm thanh ==")
    inputs = list_input_devices()
    outputs = list_output_devices()
    if not inputs and not outputs:
        _line(False, "Không đọc được thiết bị âm thanh (thiếu sounddevice hoặc không chạy trên Windows).")
        _line(False, "Cài: pip install sounddevice  — rồi chạy lại trong venv trên PC.")
        all_ok = False
    else:
        _line(True, f"Thấy {len(inputs)} thiết bị vào, {len(outputs)} thiết bị ra")
        cable_in = find_cable_input(outputs) or find_cable_input(inputs)
        cable_out = find_cable_output(inputs) or find_cable_output(outputs)
        all_ok &= bool(cable_in) and bool(cable_out)
        _line(bool(cable_in), f"CABLE Input: {cable_in or 'KHÔNG THẤY — cài VB-Audio Virtual Cable'}")
        _line(bool(cable_out), f"CABLE Output: {cable_out or 'KHÔNG THẤY — cài VB-Audio Virtual Cable'}")
        if not cable_in or not cable_out:
            print("   Tải tại https://vb-audio.com/Cable/ , cài, khởi động lại máy.")
        mic = [d for d in inputs if "cable" not in d.lower()]
        _line(bool(mic), f"Mic thật: {mic[0] if mic else 'không thấy — kiểm tra micro'}")
        all_ok &= bool(mic)

    print("\n== API ==")
    prov = OpenAICompatProvider(
        cfg.api.base_url,
        cfg.api.api_key,
        chat_model=cfg.api.chat_model,
        stt_model=cfg.api.stt_model,
        tts_model=cfg.api.tts_model,
    )
    status = prov.check()
    _line(status.chat, f"Chat ({cfg.api.base_url}): {status.detail}")
    _line(status.stt, f"STT endpoint: {'có' if status.stt else 'không — sẽ dùng faster-whisper cục bộ'}")
    _line(status.tts, f"TTS endpoint: {'có' if status.tts else 'không — sẽ dùng edge-tts miễn phí'}")
    if not status.chat:
        print("   Kiểm tra Base URL + API key (đã lưu chưa?) và mạng.")
        all_ok = False

    print("\n== Ghi thử loopback ==")
    if inputs or outputs:
        _record_loopback(3.0, Path("loopback_test.wav"))
    else:
        _line(False, "Bỏ qua vì không có thiết bị âm thanh.")

    print("\n== Kết quả ==")
    if all_ok:
        print(f"{OK} Mọi thứ sẵn sàng. Chạy: python -m vat")
        return 0
    print(f"{FAIL} Còn mục chưa đạt — xem hướng dẫn ở trên.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
