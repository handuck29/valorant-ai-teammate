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
from vat import paths
from vat.draw.commands import describe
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
    import numpy as np

    from vat.audio.capture import LoopbackCapture, MicCapture, to_mono16k
    from vat.audio.devices import find_cable_input, list_output_devices
    from vat.audio.echo_guard import EchoGuard
    from vat.audio.mixer import CableOutput, Mixer, SpeakerOutput
    from vat.audio.player import VoicePlayer, resample_to
    from vat.audio.runtime import BargeIn, TTSWorker, to_pcm16, voice_over_may
    from vat.audio.vad import Segmenter, bandpass, frame_energy
    from vat.draw.overlay import OverlayController

    providers = build_provider(cfg)
    status = providers.check()
    state.engine = pick_engines(status)
    state.provider_factory = lambda c: build_provider(c).check()

    def report_error(message: str) -> None:
        state.note_error(message)

    stt = STTEngine(providers, on_error=report_error)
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
    echo = EchoGuard()
    loop_echo = EchoGuard(tail_ms=700)  # Bluetooth headsets lag more than wired
    outputs = list_output_devices()
    mode = (cfg.audio.output_mode or "auto").strip().lower()
    if mode not in ("auto", "cable", "speakers"):
        mode = "auto"
    cable_device = cfg.audio.cable_device or find_cable_input(outputs)
    cable_mode = mode == "cable" or (mode == "auto" and bool(cable_device))
    sample_rate = cfg.audio.sample_rate
    if cable_mode:
        if not cable_device:
            # Explicit cable mode with nothing configured: explain how to install it.
            from vat.audio.devices import require_cable

            cable_device = require_cable(outputs)
        out = CableOutput(cable_device, sample_rate=sample_rate)
        state.audio_status = "cable"
    else:
        # Quán net / máy không có VB-Cable: May nói vào tai nghe của bạn,
        # mic thật vẫn do Valorant dùng trực tiếp.
        out = SpeakerOutput("", sample_rate=sample_rate)
        state.audio_status = "speakers"

    overlay = OverlayController(
        enabled=cfg.draw.enabled,
        font_size=cfg.draw.font_size,
        x=cfg.draw.x,
        y=cfg.draw.y,
        on_status=lambda text: setattr(state, "overlay_status", text),
    )
    if cfg.draw.enabled:
        overlay.start()

    loopback.start()
    mic.start()
    out.start()
    # The cable may have opened at its own rate (e.g. 44.1 kHz); everything
    # downstream must use the rate actually in use, not the config value.
    sample_rate = out.sample_rate
    mixer = Mixer(sample_rate=sample_rate)
    block, stt_block, block_s = block_sizes(sample_rate)
    player = VoicePlayer(sample_rate=sample_rate, block=block)
    state.audio_status = "cable" if cable_mode else "speakers"

    worker = TTSWorker(tts, player, on_failed=report_error)
    worker.start()
    seg_loop = Segmenter(cfg.gate)
    seg_mic = Segmenter(cfg.gate)
    barge = BargeIn(threshold_s=0.3)

    def note(kind: str, text: str, source: str = "", note: str = "") -> None:
        state.transcript.append(
            {
                "ts": time.strftime("%H:%M:%S"),
                "kind": kind,
                "source": source,
                "text": text,
                "note": note,
            }
        )

    if not cable_mode:
        note(
            "info",
            "Chế độ tai nghe (quán net): May nói vào tai bạn, đồng đội KHÔNG nghe. "
            "Muốn May nói vào voice chat cần VB-Cable + quyền admin.",
        )

    def speak(text: str) -> None:
        worker.submit(text)

    def send_to_stt(utterance: np.ndarray, source: str) -> None:
        # Never block the audio path on budget: the mic keeps flowing to the
        # cable, May just stops answering once the limit is hit.
        if cost.over_budget():
            return
        pcm = to_pcm16(utterance)
        if source == "loopback":
            pcm = to_pcm16(bandpass(utterance, 16000).astype(np.float32))
        transcript = stt.transcribe(pcm, source=source)
        if not transcript:
            return
        result = orchestrator.handle(transcript)
        note("heard", transcript.text, source=transcript.source, note=result.decision)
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
            note("may", result.say)
            speak(result.say)
            history.append((transcript.text, result.say))
            del history[:-6]
            usage = getattr(providers, "last_usage", {}) or {}
            cost.add(estimate_cost(usage, cfg.api.price_in_per_1m, cfg.api.price_out_per_1m))
        if result.draw:
            overlay.apply(result.draw)
            note("draw", describe(list(result.draw)))

    helper = _spawn_watchdog(state.config, cable_device=cable_device) if cfg.watchdog and cable_mode else None
    next_tick = time.monotonic()

    try:
        while not stop.is_set():
            mixer.set_bypass(state.bypass)
            _apply_live_config(state, tts, orchestrator, provider=providers, overlay=overlay)

            if state.draw_clear_pending:
                state.draw_clear_pending = False
                overlay.clear()

            if state.intro_pending and not cost.over_budget():
                state.intro_pending = False
                line = f"Mình là {ai_name}, AI nói qua mic, vào trận thôi."
                note("may", line)
                speak(line)

            if cost.over_budget() and not cost.exceeded_logged:
                cost.exceeded_logged = True
                state.note_error(
                    f"Đã vượt hạn mức ${cost.budget_usd:.2f} (dùng ${cost.total:.4f}). "
                    "May ngừng nói; tăng budget_usd trong config để nói tiếp."
                )
                log.warning("Vượt hạn mức chi phí, May tạm dừng nói")

            if state.forced_says and not player.active and not cost.over_budget():
                topic = state.forced_says.pop(0)
                reply = orchestrator.handle(
                    Transcript(text=f"{state.config.may.name} ơi {topic}", source="forced")
                )
                if reply.say:
                    note("may", reply.say)
                    speak(reply.say)

            mic_pcm = mic.read(stt_block)
            loop_pcm = loopback.read(stt_block)
            now = time.monotonic()

            # Barge-in: a human (mic or teammate through the game) talks over
            # May for >= 0.3 s → stop her immediately.
            ai_speaking = player.active
            loop_energy = frame_energy(loop_pcm)
            if not cable_mode and (ai_speaking or loop_echo.is_echo(now)):
                # In speaker mode the loopback also carries May's own voice.
                loop_energy = 0.0
            voice = ai_speaking and voice_over_may(
                mic_energy=frame_energy(mic_pcm),
                loop_energy=loop_energy,
                echo_active=echo.is_echo(now),
                floor=cfg.gate.energy_floor,
                speaker_mode=not cable_mode,
            )
            if barge.push(speaking=ai_speaking, voice=voice, dt=block_s):
                worker.cancel()

            # Teammates come through loopback. In cable mode it never carries
            # May's voice; in speaker mode it does, so skip while she talks.
            for utterance in seg_loop.push(loop_pcm):
                if not cable_mode and (player.active or loop_echo.is_echo(time.monotonic())):
                    continue
                send_to_stt(utterance, "loopback")

            # The mic does carry May's echo, so skip it while the echo window is open.
            for utterance in seg_mic.push(mic_pcm):
                if not echo.is_echo(time.monotonic()):
                    send_to_stt(utterance, "mic")

            if cable_mode:
                report_cable_failure(state, out)

            voice_chunk = player.next_chunk(block)
            if voice_chunk is not None:
                echo.note_tts(block_s, time.monotonic())
                if not cable_mode:
                    loop_echo.note_tts(block_s, time.monotonic())
            if cable_mode:
                mic_out = resample_to(mic_pcm, 16000, sample_rate)
                out.write(mixer.mix(mic_out, voice_chunk))
            elif voice_chunk is not None and not state.bypass:
                # Never write the mic here: it would loop through the speakers.
                out.write(voice_chunk)

            next_tick += block_s
            delay = next_tick - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -0.5:
                next_tick = time.monotonic()
    except KeyboardInterrupt:
        pass
    finally:
        mixer.set_bypass(True)
        worker.stop()
        overlay.stop()
        loopback.stop()
        mic.stop()
        out.stop()
        _stop_watchdog(helper)


def _apply_live_config(state: AppState, tts, orchestrator, provider=None, overlay=None) -> None:
    """Dashboard edits take effect without restarting the app."""
    live = state.config
    if overlay is not None and not getattr(overlay, "failed", False):
        want = bool(live.draw.enabled)
        if want != overlay.enabled:
            overlay.set_enabled(want)
    if tts is not None and tts.voice != live.api.tts_voice:
        tts.voice = live.api.tts_voice
    if state.cost.budget_usd != live.api.budget_usd:
        state.cost.set_budget(live.api.budget_usd)
    ai_name = live.may.name.capitalize()
    if orchestrator.ai_name != ai_name:
        orchestrator.ai_name = ai_name
    state.gate.set_context(
        agent=live.may.agent,
        nickname=live.may.nickname,
        teammates=live.may.teammates,
    )
    if provider is not None:
        # The first thing a user does is paste base_url/api_key in the dashboard;
        # without this the running app keeps failing with "chưa có API key".
        from vat.providers.openai_compat import normalize_base_url

        base = normalize_base_url(live.api.base_url)
        if getattr(provider, "base_url", None) != base:
            provider.base_url = base
        if getattr(provider, "api_key", None) != live.api.api_key:
            provider.api_key = live.api.api_key
        for field in ("chat_model", "stt_model", "tts_model"):
            want = getattr(live.api, field)
            if getattr(provider, field, None) != want:
                setattr(provider, field, want)


def report_cable_failure(state: AppState, out, *, _flag: list[bool] | None = None) -> bool:
    """Tell the user when the virtual cable drops, and when it comes back.

    `CableOutput.write` swallows errors so the audio loop survives; without this
    the mic would silently stop reaching teammates. Returns True when it just
    announced a failure.
    """
    was_failed = state.__dict__.setdefault("_cable_failed", False)
    if getattr(out, "failed", False):
        if not was_failed:
            state.__dict__["_cable_failed"] = True
            state.note_error(
                f"Mất CABLE Input — mic của bạn hiện không tới đồng đội "
                f"({getattr(out, 'error', '') or 'lỗi thiết bị'}). "
                "Kiểm tra VB-Cable rồi khởi động lại app."
            )
            return True
        return False
    if was_failed:
        state.__dict__["_cable_failed"] = False
        state.note_error("CABLE Input đã hoạt động lại, mic của bạn đã trở lại.")
    return False


def block_sizes(sample_rate: int) -> tuple[int, int, float]:
    """One 20 ms block at the cable rate, and the matching 16 kHz STT block."""
    rate = max(int(sample_rate), 8000)
    block = int(rate / 50)
    return block, int(16000 / 50), block / float(rate)


def _spawn_watchdog(cfg: AppConfig, *, cable_device: str = ""):
    """Start the mic watchdog helper so the mic survives an app crash.

    `cable_device` must be the *resolved* cable name: `cfg.audio.cable_device`
    is empty by default (auto-detect), and the helper cannot resolve it on its
    own — with no name it would forward the mic to the default speakers.
    """
    import os
    import subprocess

    if paths.is_frozen():
        # A one-file exe has no `python -m`; re-launch the exe in helper mode.
        argv = [sys.executable, "--watchdog-helper", "--parent-pid", str(os.getpid())]
    else:
        argv = [
            sys.executable, "-m", "vat.audio.helper",
            "--parent-pid", str(os.getpid()),
        ]
    if cfg.audio.mic_device:
        argv += ["--mic", cfg.audio.mic_device]
    resolved_cable = cable_device or cfg.audio.cable_device
    if resolved_cable:
        argv += ["--cable", resolved_cable]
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


def run_offline(
    cfg: AppConfig,
    stop: threading.Event,
    *,
    state: AppState | None = None,
    orchestrator: Orchestrator | None = None,
    overlay=None,
) -> None:  # pragma: no cover
    """Chế độ gõ chữ: chạy được mọi nơi, không cần âm thanh. Dùng để thử pipeline.

    When the dashboard is up (`state` given) the loop must share its Session and
    Gate so mute / ép nói / Bắt đầu trận / sửa config on the page take effect.
    """
    if orchestrator is None:
        providers = build_provider(cfg)
        status = providers.check()
        ai_name = cfg.may.name.capitalize()
        print(f"May offline — chat={'ok' if status.chat else 'lỗi'}, stt={'ok' if status.stt else 'thiếu'}, tts={'ok' if status.tts else 'thiếu'}")
        if not status.chat:
            print("Không gọi được API chat. Kiểm tra Base URL/API key trong dashboard.")
        orchestrator = Orchestrator(
            gate=state.gate if state is not None else Gate(cfg.may),
            session=state.session if state is not None else Session(cfg.gate),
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

    def sync_and_check_budget() -> bool:
        """Re-read dashboard config; True when the limit blocks May right now."""
        if state is None:
            return False
        _apply_live_config(
            state,
            None,
            orchestrator,
            provider=getattr(orchestrator, "provider", None),
            overlay=overlay,
        )
        if not state.cost.over_budget():
            return False
        if not state.cost.exceeded_logged:
            state.cost.exceeded_logged = True
            print(
                f"[dừng: đã vượt hạn mức ${state.cost.budget_usd:.2f} "
                f"(đã dùng ${state.cost.total:.4f}). Tăng budget_usd để nói tiếp.]"
            )
        return True

    while not stop.is_set():
        over = sync_and_check_budget()
        if state is not None and state.draw_clear_pending:
            state.draw_clear_pending = False
            if overlay is not None:
                overlay.clear()
        if state is not None and state.forced_says and not over:
            topic = state.forced_says.pop(0)
            reply = orchestrator.handle(
                Transcript(text=f"{cfg.may.name} ơi {topic}", source="forced")
            )
            if reply.say:
                print(f"May: {reply.say}")
            if reply.draw and overlay is not None:
                overlay.apply(reply.draw)
            continue
        try:
            text = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in ("exit", "quit"):
            break
        if not text:
            continue
        # Re-check after input: the user may have just raised the budget.
        if sync_and_check_budget():
            continue
        result = orchestrator.handle(Transcript(text=text, source="typed"))
        if result.say:
            print(f"May: {result.say}")
        if result.draw and overlay is not None:
            overlay.apply(result.draw)
            print(f"[vẽ: {describe(list(result.draw))}]")
        elif result.reason and result.decision in ("error", "suppressed"):
            print(f"[bỏ qua: {result.decision} — {result.reason}]")
        else:
            print(f"[bỏ qua: {result.decision}]")


def ensure_utf8_console() -> bool:
    """Force UTF-8 on stdout/stderr so Vietnamese does not crash the app.

    A Windows console defaults to the ANSI code page (cp1252 on non-Vietnamese
    Windows). Printing "May — đồng đội" then raises UnicodeEncodeError and, in
    a one-file exe, kills the process before anything starts.
    """
    utf8 = "utf-8"
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding=utf8, errors="backslashreplace")
        except Exception:
            # In-memory streams (capture, tests) have no encoding to change.
            pass
    return True


def main(argv: list[str] | None = None) -> int:
    ensure_utf8_console()
    argv = list(sys.argv[1:] if argv is None else argv)

    # The one-file exe re-launches itself for the watchdog; handle that before
    # argparse so the flag is not rejected as an unknown option.
    if "--watchdog-helper" in argv:
        from vat.audio import helper as watchdog

        rest = [a for a in argv if a != "--watchdog-helper"]
        return watchdog.main(rest)

    parser = argparse.ArgumentParser(description="May — đồng đội AI cho Valorant")
    parser.add_argument("--config", default=None, help="đường dẫn config.toml")
    parser.add_argument("--check", action="store_true", help="chỉ kiểm tra thiết bị/API rồi thoát")
    parser.add_argument("--no-ui", action="store_true", help="không mở dashboard")
    parser.add_argument("--offline", action="store_true", help="chế độ gõ chữ, không cần âm thanh")
    parser.add_argument(
        "--check-overlay",
        action="store_true",
        help="mở thử cửa sổ vẽ màn hình rồi thoát (không cần âm thanh/API)",
    )
    args = parser.parse_args(argv)

    if args.check_overlay:
        from vat.draw.model import Line
        from vat.draw.overlay import TkOverlay

        try:
            window = TkOverlay()
            window.show([Line(text="Bom 0:40", kind="timer")])
            window.root.update()
            window.root.after(80, window.close)
            window.mainloop()
        except Exception as exc:  # noqa: BLE001 - tell the user what is missing
            print(f"Không mở được overlay: {exc}", file=sys.stderr)
            return 2
        print("Overlay OK — Tkinter và cửa sổ trong suốt hoạt động.")
        return 0

    cfg = load_config(Path(args.config) if args.config else None)
    log_path = paths.logs_path(f"session-{time.strftime('%Y%m%d')}.jsonl")
    vat_logging.setup("INFO", path=log_path)

    if args.check:
        from vat.setup_check import main as check_main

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
    providers = build_provider(cfg)
    status = providers.check()
    ai_name = cfg.may.name.capitalize()
    print(
        f"May offline — chat={'ok' if status.chat else 'lỗi'}, "
        f"stt={'ok' if status.stt else 'thiếu'}, tts={'ok' if status.tts else 'thiếu'}"
    )
    if not status.chat:
        print("Không gọi được API chat. Kiểm tra Base URL/API key trong dashboard.")

    def context_provider() -> TurnContext:
        # Read live so dashboard edits apply without restarting.
        live = state.config
        match = state.match
        return TurnContext(
            agent=live.may.agent,
            nickname=live.may.nickname,
            teammates=list(live.may.teammates),
            map_name=match.get("map_name", ""),
            side=match.get("side", ""),
            score=match.get("score", ""),
            round_no=int(match.get("round_no", 0) or 0),
        )

    orchestrator = Orchestrator(
        gate=state.gate,
        session=state.session,
        provider=providers,
        persona=load_persona(),
        ai_name=ai_name,
        context_provider=context_provider,
    )
    from vat.draw.overlay import OverlayController

    overlay = OverlayController(
        enabled=cfg.draw.enabled,
        font_size=cfg.draw.font_size,
        x=cfg.draw.x,
        y=cfg.draw.y,
        on_status=lambda text: setattr(state, "overlay_status", text),
    )
    if cfg.draw.enabled:
        overlay.start()
    try:
        run_offline(cfg, stop, state=state, orchestrator=orchestrator, overlay=overlay)
    finally:
        overlay.stop()
        stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
