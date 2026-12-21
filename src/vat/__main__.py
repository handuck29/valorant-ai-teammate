"""Entrypoint: wires audio, pipeline and dashboard together."""

from __future__ import annotations

import argparse
import logging
import sys
import threading
import time
from pathlib import Path

from vat.audio.devices import DeviceError
from vat.audio.echo_guard import EchoGuard
from vat.config import AppConfig, load_config
from vat.pipeline.brain import TurnContext, load_persona
from vat.pipeline.gate import Gate
from vat.pipeline.orchestrator import Orchestrator
from vat.pipeline.session import CostMeter, Session, estimate_cost
from vat.pipeline.stt import STTEngine
from vat.pipeline.tts import TTSEngine, pick_engines
from vat.providers.base import Provider, ProviderError
from vat.providers.openai_compat import OpenAICompatProvider
from vat.types import Transcript
from vat.ui.server import AppState, create_app
from vat.util import logging as vat_logging

log = logging.getLogger("vat")

DEFAULT_CONTEXT = {
    "map_name": "",
    "side": "",
    "score": "",
    "round_no": 0,
}


def build_provider(cfg: AppConfig) -> OpenAICompatProvider:
    return OpenAICompatProvider(
        cfg.api.base_url,
        cfg.api.api_key,
        chat_model=cfg.api.chat_model,
        stt_model=cfg.api.stt_model,
        tts_model=cfg.api.tts_model,
        timeout_s=cfg.api.timeout_s,
    )


def _run_audio(cfg: AppConfig, state: AppState, stop: threading.Event) -> None:  # pragma: no cover
    """Vòng lặp âm thanh thật. Chỉ chạy được trên Windows có thiết bị âm thanh."""
    from vat.audio.capture import LoopbackCapture, MicCapture
    from vat.audio.devices import require_cable
    from vat.audio.mixer import CableOutput, Mixer
    from vat.audio.vad import Segmenter, bandpass

    providers = build_provider(cfg)
    status = providers.check()
    state.engine = pick_engines(status)
    state.provider_factory = lambda c: build_provider(c).check()
    stt = STTEngine(providers)
    tts = TTSEngine(providers, voice=cfg.api.tts_voice)
    persona = load_persona()
    ai_name = cfg.may.name.capitalize()
    history: list[tuple[str, str]] = []

    def context_provider() -> TurnContext:
        match = state.match
        return TurnContext(
            agent=state.config.may.agent,
            nickname=state.config.may.nickname,
            teammates=list(state.config.may.teammates),
            map_name=match.get("map_name", ""),
            side=match.get("side", ""),
            score=match.get("score", ""),
            round_no=int(match.get("round_no", 0) or 0),
            history=list(history[-6:]),
        )

    gate = Gate(cfg.may)
    session = Session(cfg.gate)
    state.gate = gate
    state.session = session
    cost = CostMeter(budget_usd=cfg.api.budget_usd)
    state.cost = cost
    orchestrator = Orchestrator(
        gate=gate,
        session=session,
        provider=providers,
        persona=persona,
        ai_name=ai_name,
        context_provider=context_provider,
    )

    loopback = LoopbackCapture(cfg.audio)
    mic = MicCapture(cfg.audio)
    mixer = Mixer(sample_rate=cfg.audio.sample_rate)
    echo = EchoGuard()
    cable_device = require_cable(
        [cfg.audio.cable_device] if cfg.audio.cable_device else []
    )
    out = CableOutput(cable_device, sample_rate=cfg.audio.sample_rate)

    loopback.start()
    mic.start()
    out.start()

    seg_loop = Segmenter(cfg.gate)
    seg_mic = Segmenter(cfg.gate)

    speaking = {"active": False, "until": 0.0}
    tts_lock = threading.Lock()
    tts_chunks: list = []

    def say(text: str) -> None:
        chunks = list(tts.speak(text))
        if not chunks:
            return
        audio = b"".join(chunks)
        import numpy as np

        pcm24 = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        # 24k -> 48k đơn giản bằng lặp mẫu (đủ tốt cho giọng nói ngắn)
        from vat.audio.capture import to_mono16k
        pcm48 = np.interp(
            np.linspace(0, pcm24.size - 1, pcm24.size * 2),
            np.arange(pcm24.size),
            pcm24,
        ).astype(np.float32)
        dur = pcm48.size / cfg.audio.sample_rate
        speaking["active"] = True
        speaking["until"] = time.monotonic() + dur
        echo.note_tts(dur, time.monotonic())
        with tts_lock:
            tts_chunks.append(pcm48)
        _ = to_mono16k

    def handle_transcript(transcript: Transcript) -> None:
        result = orchestrator.handle(transcript)
        state.transcript.append(
            {
                "ts": time.strftime("%H:%M:%S"),
                "kind": "heard",
                "source": transcript.source,
                "text": transcript.text,
                "note": result.decision,
            }
        )
        vat_logging.log_turn(
            {
                "heard": transcript.text,
                "source": transcript.source,
                "decision": result.decision,
                "say": result.say,
                "reason": result.reason,
            }
        )
        if result.say:
            state.transcript.append(
                {"ts": time.strftime("%H:%M:%S"), "kind": "may", "text": result.say}
            )
            say(result.say)
            history.append((transcript.text, result.say))
            del history[:-6]
            usage = getattr(providers, "last_usage", {}) or {}
            cost.add(
                estimate_cost(
                    usage, cfg.api.price_in_per_1m, cfg.api.price_out_per_1m
                )
            )

    helper = _spawn_watchdog(state.config) if cfg.watchdog else None

    try:
        while not stop.is_set():
            mixer.set_bypass(state.bypass)
            now = time.monotonic()
            speaking["active"] = now < speaking["until"]

            if state.intro_pending:
                state.intro_pending = False
                say(f"Mình là {ai_name}, AI nói qua mic, vào trận thôi.")
                state.transcript.append(
                    {"ts": time.strftime("%H:%M:%S"), "kind": "may", "text": f"Mình là {ai_name}, AI nói qua mic, vào trận thôi."}
                )

            if state.forced_says and not speaking["active"]:
                topic = state.forced_says.pop(0)
                reply = orchestrator.handle(Transcript(text=f"{cfg.may.name} ơi {topic}", source="forced"))
                if reply.say:
                    state.transcript.append(
                        {"ts": time.strftime("%H:%M:%S"), "kind": "may", "text": reply.say}
                    )
                    say(reply.say)

            mic_pcm = mic.read(3200)
            loop_pcm = loopback.read(3200)

            voice_active = False
            if speaking["active"] and echo.remaining(now) < 4.0:
                # Barge-in: ai đang nói mà mic có tiếng người
                from vat.audio.vad import frame_energy

                if frame_energy(mic_pcm) > cfg.gate.energy_floor * 4:
                    voice_active = True
            if speaking["active"] and voice_active and echo.remaining(now) < 1.5:
                # người nói chen vào => dừng TTS
                speaking["until"] = now
                with tts_lock:
                    tts_chunks.clear()

            if not echo.is_echo(now):
                for utt in seg_loop.push(loop_pcm):
                    t = stt.transcribe(bandpass(utt, 16000).astype("float32").tobytes(), source="loopback")
                    if t:
                        handle_transcript(t)

            for utt in seg_mic.push(mic_pcm):
                if echo.is_echo(time.monotonic()):
                    continue
                t = stt.transcribe(utt.tobytes(), source="mic")
                if t:
                    handle_transcript(t)

            with tts_lock:
                pending = tts_chunks.pop(0) if tts_chunks else None
            mix = mixer.mix(mic_pcm, pending)
            out.write(mix)
            time.sleep(0.01)
    except KeyboardInterrupt:
        pass
    finally:
        mixer.set_bypass(True)
        loopback.stop()
        mic.stop()
        out.stop()
        _stop_watchdog(helper)


def _spawn_watchdog(cfg: AppConfig):  # pragma: no cover - needs Windows audio
    """Start the mic watchdog helper so the mic survives an app crash."""
    import os
    import subprocess

    argv = [
        sys.executable, "-m", "vat.audio.helper",
        "--parent-pid", str(os.getpid()),
    ]
    if cfg.audio.mic_device:
        argv += ["--mic", cfg.audio.mic_device]
    if cfg.audio.cable_device:
        argv += ["--cable", cfg.audio.cable_device]
    try:
        return subprocess.Popen(argv)
    except Exception as exc:  # noqa: BLE001 - watchdog is best effort
        print(f"Không bật được watchdog: {exc}", file=sys.stderr)
        return None


def _stop_watchdog(proc) -> None:  # pragma: no cover
    if proc is None:
        return
    try:
        proc.terminate()
    except Exception:
        pass


def run_offline(cfg: AppConfig, stop: threading.Event) -> None:  # pragma: no cover
    """Chế độ gõ chữ: chạy được mọi nơi, không cần âm thanh. Dùng để thử pipeline."""
    providers = build_provider(cfg)
    status = providers.check()
    ai_name = cfg.may.name.capitalize()
    print(f"May offline — chat={'ok' if status.chat else 'lỗi'}, stt={'ok' if status.stt else 'thiếu'}, tts={'ok' if status.tts else 'thiếu'}")
    if not status.chat:
        print("Không gọi được API chat. Kiểm tra Base URL/API key trong dashboard.")
    gate = Gate(cfg.may)
    session = Session(cfg.gate)
    orchestrator = Orchestrator(
        gate=gate,
        session=session,
        provider=providers,
        persona=load_persona(),
        ai_name=ai_name,
        context_provider=lambda: TurnContext(
            agent=cfg.may.agent,
            nickname=cfg.may.nickname,
            teammates=cfg.may.teammates,
        ),
    )
    print("Gõ câu như đồng đội nói (vd 'ê may vào A đi'). 'exit' để thoát.")
    while not stop.is_set():
        try:
            text = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in ("exit", "quit"):
            break
        if not text:
            continue
        result = orchestrator.handle(Transcript(text=text, source="typed"))
        if result.say:
            print(f"May: {result.say}")
        else:
            print(f"[bỏ qua: {result.decision}]")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="May — đồng đội AI cho Valorant")
    parser.add_argument("--config", default=None, help="đường dẫn config.toml")
    parser.add_argument("--check", action="store_true", help="chỉ kiểm tra thiết bị/API rồi thoát")
    parser.add_argument("--no-ui", action="store_true", help="không mở dashboard")
    parser.add_argument("--offline", action="store_true", help="chế độ gõ chữ, không cần âm thanh")
    args = parser.parse_args(argv)

    cfg = load_config(Path(args.config) if args.config else None)
    log_path = Path("logs") / f"session-{time.strftime('%Y%m%d')}.jsonl"
    vat_logging.setup("INFO", path=log_path)

    if args.check:
        from scripts.setup_check import main as check_main

        return check_main(["--config", args.config] if args.config else [])

    if args.offline:
        return _run_offline_mode(cfg, args)

    state = AppState(
        config=cfg,
        session=Session(cfg.gate),
        gate=Gate(cfg.may),
        config_path=Path(args.config) if args.config else None,
        cost=CostMeter(budget_usd=cfg.api.budget_usd),
        provider_factory=lambda c: build_provider(c).check(),
    )

    stop = threading.Event()
    ui_thread = None
    if not args.no_ui:
        import uvicorn

        app = create_app(state)
        host = "0.0.0.0" if cfg.ui.allow_lan else "127.0.0.1"
        if cfg.ui.allow_lan and not cfg.ui.token:
            import secrets

            cfg.ui.token = secrets.token_urlsafe(16)
            print(f"Token LAN: {cfg.ui.token}")

        def serve() -> None:
            uvicorn.run(app, host=host, port=cfg.ui.port, log_level="warning")

        ui_thread = threading.Thread(target=serve, daemon=True)
        ui_thread.start()
        print(f"Dashboard: http://127.0.0.1:{cfg.ui.port}")

    try:
        _run_audio(cfg, state, stop)
    except DeviceError as exc:
        print(f"Lỗi thiết bị âm thanh: {exc}", file=sys.stderr)
        print("Gợi ý: chạy 'python -m vat --check' để kiểm tra, hoặc thêm --offline để gõ chữ.", file=sys.stderr)
        return 2
    except ProviderError as exc:
        print(f"Lỗi API: {exc}", file=sys.stderr)
        return 3
    finally:
        stop.set()
    return 0


def _run_offline_mode(cfg: AppConfig, args) -> int:  # pragma: no cover
    """Start dashboard + keyboard loop."""
    import threading as _t

    state = AppState(
        config=cfg,
        session=Session(cfg.gate),
        gate=Gate(cfg.may),
        config_path=Path(args.config) if args.config else None,
        cost=CostMeter(budget_usd=cfg.api.budget_usd),
        provider_factory=lambda c: build_provider(c).check(),
    )
    stop = _t.Event()
    if not args.no_ui:
        import uvicorn

        app = create_app(state)
        host = "0.0.0.0" if cfg.ui.allow_lan else "127.0.0.1"
        _t.Thread(
            target=lambda: uvicorn.run(app, host=host, port=cfg.ui.port, log_level="warning"),
            daemon=True,
        ).start()
        print(f"Dashboard: http://127.0.0.1:{cfg.ui.port}")
    try:
        run_offline(cfg, stop)
    finally:
        stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
