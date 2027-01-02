"""Entrypoint: wires audio, pipeline and dashboard together."""

from __future__ import annotations

import argparse
import http.client
import logging
import os
import socket
import sys
import threading
import time
import traceback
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
from vat.memory import MemoryStore
from vat.ui.server import AppState, create_app, ensure_control, ensure_memory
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
    from vat.audio.runtime import (
        BargeIn,
        TTSWorker,
        loopback_carries_may,
        route_audio_block,
        to_pcm16,
        voice_over_may,
    )
    from vat.audio.vad import Segmenter, bandpass, frame_energy
    from vat.draw.overlay import OverlayController

    providers = build_provider(cfg)
    status = providers.check()
    state.engine = pick_engines(status)
    state.provider_factory = lambda c: build_provider(c).check()

    def report_component_error(source: str):
        def _report(message: str) -> None:
            state.note_error(message, source=source)

        return _report

    def report_component_recovered(source: str) -> None:
        state.clear_error(source=source)

    stt = STTEngine(
        providers,
        on_error=report_component_error("stt"),
        on_recovered=lambda: report_component_recovered("stt"),
    )
    tts = TTSEngine(providers, voice=cfg.api.tts_voice)
    persona = load_persona()
    ai_name = cfg.may.name.capitalize()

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
        config_provider=lambda: state.config,
        control=ensure_control(state),
        memory=ensure_memory(state),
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
    monitor = None
    if cable_mode and cfg.audio.monitor_cable:
        # Cable mode normally sends May only into the virtual cable, so the
        # player hears nothing. Monitor to the default output (headphones) so
        # the user hears the answer too; a missing headset must not stop the mic.
        candidate = SpeakerOutput("", sample_rate=sample_rate)
        try:
            candidate.start()
            monitor = candidate
        except Exception as exc:  # noqa: BLE001 - cable is more important
            state.note_error(
                "Không phát được giọng May ra tai nghe (vẫn nói vào cable): "
                f"{exc}"
            )
    loop_carries_may = loopback_carries_may(
        cable_mode=cable_mode, monitor_cable=monitor is not None
    )
    mixer = Mixer(sample_rate=sample_rate)
    block, stt_block, block_s = block_sizes(sample_rate)
    player = VoicePlayer(sample_rate=sample_rate, block=block)
    state.audio_status = "cable" if cable_mode else "speakers"

    worker = TTSWorker(
        tts,
        player,
        on_failed=report_component_error("tts"),
        on_recovered=lambda: report_component_recovered("tts"),
    )
    worker.start()

    ptt = None
    if cable_mode:
        # Created even while disabled so enabling it in the dashboard works
        # without a restart; it reads state.config.ptt on every block.
        try:
            from vat.audio.ptt import PttController, WindowsPttBackend

            ptt = PttController(
                WindowsPttBackend(),
                lambda: state.config.ptt,
                on_error=report_component_error("ptt"),
            )
        except Exception as exc:  # noqa: BLE001 - optional helper
            ptt = None
            if cfg.ptt.enabled:
                state.note_error(f"Không bật được tự giữ phím PTT: {exc}")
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

    # Voice control commands finish asynchronously in ControlService; their
    # reply is spoken through the same TTS worker.
    state.say_sink = speak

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
            if loop_carries_may and (ai_speaking or loop_echo.is_echo(now)):
                # Speaker mode / cable monitor: the loopback carries May's voice.
                loop_energy = 0.0
            voice = ai_speaking and voice_over_may(
                mic_energy=frame_energy(mic_pcm),
                loop_energy=loop_energy,
                echo_active=echo.is_echo(now),
                floor=cfg.gate.energy_floor,
                speaker_mode=loop_carries_may,
            )
            if barge.push(speaking=ai_speaking, voice=voice, dt=block_s):
                worker.cancel()
                if ptt is not None:
                    ptt.cancel()

            # Teammates come through loopback. When the loopback also carries
            # May (speaker mode or cable monitor), skip it while she talks.
            for utterance in seg_loop.push(loop_pcm):
                if loop_carries_may and (
                    player.active or loop_echo.is_echo(time.monotonic())
                ):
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
                if loop_carries_may:
                    loop_echo.note_tts(block_s, time.monotonic())
            if ptt is not None:
                # Press before the first cable block so the game is already
                # transmitting when May's voice arrives.
                ptt.tick(
                    speaking=(
                        voice_chunk is not None
                        and not state.bypass
                        and not getattr(out, "failed", False)
                    ),
                    now=time.monotonic(),
                )
            route_audio_block(
                cable_mode=cable_mode,
                out=out,
                monitor=monitor,
                mixer=mixer,
                mic_pcm=mic_pcm,
                voice_chunk=voice_chunk,
                bypass=state.bypass,
                resample_to=resample_to,
            )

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
        if ptt is not None:
            ptt.release()
        worker.stop()
        overlay.stop()
        loopback.stop()
        mic.stop()
        if monitor is not None:
            monitor.stop()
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
    from vat.proc import hidden_process_kwargs

    try:
        return subprocess.Popen(argv, **hidden_process_kwargs())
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
    control = ensure_control(state) if state is not None else None
    if state is not None and state.say_sink is None:
        state.say_sink = lambda text: print(f"May: {text}")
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
            config_provider=lambda: state.config if state is not None else cfg,
            control=control,
            memory=ensure_memory(state)
            if state is not None
            else MemoryStore(paths.app_dir() / "memory.json", max_notes=cfg.memory.max_notes),
        )
    elif control is not None and getattr(orchestrator, "control", None) is None:
        orchestrator.control = control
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


def _run_check_screen() -> int:
    """Capture one frame, print backend/size/bytes; never call the API or save."""
    from vat.vision.capture import CaptureError, capture_screen_jpeg

    try:
        frame = capture_screen_jpeg(max_width=1280, quality=80)
    except CaptureError as exc:
        print(f"Không chụp được màn hình: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - headless/VM can fail in many ways
        print(f"Không chụp được màn hình: {exc}", file=sys.stderr)
        return 2
    print(
        "Chụp màn hình OK — "
        f"backend={frame.backend}, {frame.width}x{frame.height}, "
        f"JPEG {len(frame.jpeg)} byte (ảnh chỉ nằm trong RAM, không lưu file)."
    )
    return 0


def _run_check_ptt() -> int:
    """Report the foreground process and whether SendInput is usable."""
    try:
        from vat.audio.ptt import (
            WindowsPttBackend,
            process_name_matches_valorant,
        )

        backend = WindowsPttBackend()
        foreground = backend.foreground_process()
    except Exception as exc:  # noqa: BLE001 - clear message on non-Windows
        print(f"Không kiểm tra được PTT: {exc}", file=sys.stderr)
        return 2
    label = foreground or "(không đọc được tiến trình foreground)"
    if process_name_matches_valorant(foreground):
        print(f"Foreground: {label} — VALORANT đang foreground, SendInput sẵn sàng.")
        return 0
    print(f"Foreground: {label} — không phải VALORANT (hãy mở game rồi kiểm tra lại).")
    return 0 if foreground else 2


def _auto_setup_enabled(no_auto_setup: bool) -> bool:
    if no_auto_setup:
        return False
    env = os.environ.get("MAY_NO_AUTO_SETUP", "").strip().lower()
    return env not in ("1", "true", "yes", "on")


def _prepare_user_files(config_path: Path | None, *, auto_setup: bool) -> bool:
    """Lần chạy đầu: tạo config.toml + persona.md. Trả True nếu vừa tạo."""
    if not auto_setup:
        return False
    try:
        from vat import bootstrap

        result = bootstrap.ensure_user_files(config_path)
        return bool(result.get("first_run"))
    except Exception:  # noqa: BLE001 - không chặn app vì không ghi được file
        log.exception("Không tạo được config.toml/persona.md mặc định")
        return False


def _ensure_lan_token(cfg: AppConfig, config_path: Path | None) -> None:
    if not (cfg.ui.allow_lan and not cfg.ui.token):
        return
    import secrets

    cfg.ui.token = secrets.token_urlsafe(16)
    try:
        from vat.config import save_config

        save_config(cfg, config_path)
    except Exception:  # noqa: BLE001 - token vẫn dùng được trong phiên này
        log.exception("Không lưu được token LAN vào config.toml")


def _port_is_free(host: str, port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, int(port)))
        return True
    except OSError:
        return False


def _choose_ui_port(host: str, preferred: int) -> int:
    """Dùng cổng cấu hình nếu rảnh, không thì chọn cổng trống để app vẫn mở."""
    if preferred and 1 <= int(preferred) <= 65535 and _port_is_free(host, int(preferred)):
        return int(preferred)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _wait_for_server(port: int, timeout_s: float = 10.0) -> bool:
    deadline = time.monotonic() + max(0.1, timeout_s)
    while time.monotonic() < deadline:
        conn = None
        try:
            conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=0.4)
            conn.request("GET", "/api/status")
            resp = conn.getresponse()
            resp.read()
            if resp.status == 200:
                return True
        except (OSError, http.client.HTTPException):
            pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
        time.sleep(0.08)
    return False


def _start_dashboard(state: AppState, cfg: AppConfig) -> tuple[str, int]:
    """Bật server nội bộ 127.0.0.1 (hoặc LAN nếu bật allow_lan). Trả (url, port)."""
    import uvicorn

    host = "0.0.0.0" if cfg.ui.allow_lan else "127.0.0.1"
    port = _choose_ui_port(host, int(cfg.ui.port))
    if port != int(cfg.ui.port):
        print(f"Cổng {cfg.ui.port} đang bận — dashboard dùng cổng {port}.")
    app = create_app(state)

    def serve() -> None:
        uvicorn.run(app, host=host, port=port, log_level="warning")

    threading.Thread(target=serve, name="may-ui", daemon=True).start()
    base = f"http://127.0.0.1:{port}/"
    if not _wait_for_server(port):
        print("Không khởi động được dashboard nội bộ.", file=sys.stderr)
    return base, port


def _open_url_for_user(base_url: str, cfg: AppConfig) -> str:
    """URL dashboard; kèm token LAN trong #fragment để cửa sổ/trình duyệt tự đăng nhập."""
    if cfg.ui.allow_lan and cfg.ui.token:
        return f"{base_url}#token={cfg.ui.token}"
    return base_url


def _run_check_libs() -> int:
    """Import thử các thư viện đi kèm để chẩn đoán lỗi thiếu thư viện/DLL."""
    from vat import diagnostics

    checks = diagnostics.run_library_checks()
    print(diagnostics.format_report(checks))
    return 2 if any(c.status == diagnostics.FAIL_STATUS for c in checks) else 0


def _run_check_desktop() -> int:
    """Smoke test cho cửa sổ ứng dụng: pywebview + WebView2 + thư mục dữ liệu."""
    from vat import desktop

    windows = desktop.is_windows()
    print(f"Hệ điều hành: {'Windows' if windows else sys.platform}")
    mod = desktop.webview_module()
    if mod is None:
        if paths.is_frozen():
            msg = (
                "pywebview: thiếu hoặc không nạp được trong bản .exe — hãy tải lại "
                "MayValorant.exe; nếu vẫn lỗi, chạy MayValorant.exe --check-libs trong cmd."
            )
        else:
            msg = (
                "pywebview: thiếu — bản .exe đã kèm sẵn; chạy mã nguồn thì cài "
                'pip install -e ".[windows]".'
            )
        print(msg, file=sys.stderr)
        return 2
    print(f"pywebview: OK ({getattr(mod, '__version__', '?')})")
    if windows:
        from vat import bootstrap

        try:
            ver = bootstrap.webview2_version()
        except Exception:  # noqa: BLE001
            ver = ""
        print(
            "WebView2 Runtime: "
            + (ver if ver else "chưa có — app sẽ tự tải/cài khi mở cửa sổ")
        )
    storage = desktop.storage_path()
    print("Thư mục dữ liệu cửa sổ: " + (storage or "(không ghi được — dùng mặc định)"))
    return 0


def _run_audio_main(cfg: AppConfig, state: AppState, stop: threading.Event) -> int:
    """Chạy vòng lặp âm thanh ở thread chính (chế độ trình duyệt / không UI)."""
    try:
        _run_audio(cfg, state, stop)
    except DeviceError as exc:
        print(f"Lỗi thiết bị âm thanh: {exc}", file=sys.stderr)
        if paths.is_frozen():
            hint = (
                "Gợi ý: chạy 'MayValorant.exe --check-libs' (hoặc --check) trong cmd "
                "để kiểm tra, hoặc thêm --offline để gõ chữ."
            )
        else:
            hint = (
                "Gợi ý: chạy 'python -m vat --check' để kiểm tra, "
                "hoặc thêm --offline để gõ chữ."
            )
        print(hint, file=sys.stderr)
        return 2
    except ProviderError as exc:
        print(f"Lỗi API: {exc}", file=sys.stderr)
        return 3
    finally:
        stop.set()
        if state.control is not None:
            state.control.shutdown()
    return 0


def _run_audio_background(cfg: AppConfig, state: AppState, stop: threading.Event) -> None:
    """Chạy audio trong thread nền khi cửa sổ app giữ thread chính; lỗi hiện lên UI."""
    try:
        _run_audio(cfg, state, stop)
    except DeviceError as exc:
        message = (
            f"Lỗi thiết bị âm thanh: {exc} "
            "Kiểm tra micro/VB-Cable trong mục Thiết lập, hoặc đổi output_mode sang speakers."
        )
        state.note_error(message, source="audio")
        print(message, file=sys.stderr)
    except ProviderError as exc:
        message = f"Lỗi API: {exc} Kiểm tra Base URL/API key trong dashboard."
        state.note_error(message, source="provider")
        print(message, file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - cửa sổ phải sống để hiện lỗi
        message = f"Lỗi vòng lặp âm thanh: {exc}"
        state.note_error(message, source="audio")
        log.exception("Vòng lặp âm thanh dừng bất ngờ")
    finally:
        stop.set()


def _run_browser_fallback(
    cfg: AppConfig, state: AppState, url: str, stop: threading.Event
) -> int:
    from vat import desktop

    print(f"Dashboard: {url.split('#', 1)[0]}")
    if not desktop.open_in_browser(url):
        message = (
            "Không mở được cửa sổ ứng dụng lẫn trình duyệt. "
            "Cài Microsoft Edge WebView2 Runtime rồi chạy lại May."
        )
        print(message, file=sys.stderr)
        state.note_error(message, source="desktop")
        return 4
    return _run_audio_main(cfg, state, stop)


def _run_desktop_app(
    cfg: AppConfig,
    state: AppState,
    base_url: str,
    stop: threading.Event,
    *,
    auto_setup: bool = True,
) -> int:
    """Mở cửa sổ app gốc; nếu không được thì lùi về trình duyệt, không bao giờ chết im."""
    from vat import desktop

    url = _open_url_for_user(base_url, cfg)
    if not desktop.webview_available():
        return _run_browser_fallback(cfg, state, url, stop)

    try:
        if auto_setup:
            ready, detail = desktop.prepare_window(platform=sys.platform)
        else:
            ready, detail = desktop.prepare_window(
                platform=sys.platform,
                installer=lambda: (False, "Tự cài đặt đang tắt (--no-auto-setup)."),
            )
    except Exception as exc:  # noqa: BLE001
        ready, detail = False, str(exc)
    if not ready:
        print(f"Không chuẩn bị được WebView2: {detail}", file=sys.stderr)

    if not ready:
        return _run_browser_fallback(cfg, state, url, stop)

    audio_thread: list[threading.Thread] = []

    def on_start() -> None:
        worker = threading.Thread(
            target=_run_audio_background,
            args=(cfg, state, stop),
            name="may-audio",
            daemon=True,
        )
        worker.start()
        audio_thread.append(worker)

    print(f"Dashboard: {base_url}")
    opened = desktop.app_window(
        url,
        on_start=on_start,
        storage=desktop.storage_path(),
    )
    if not opened:
        stop.set()
        return _run_browser_fallback(cfg, state, url, stop)

    # Cửa sổ đã đóng: dừng audio/control và thoát.
    stop.set()
    if state.control is not None:
        try:
            state.control.shutdown()
        except Exception:  # noqa: BLE001
            pass
    for worker in audio_thread:
        worker.join(timeout=2.0)
    return 0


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
        "--browser",
        action="store_true",
        help="mở dashboard bằng trình duyệt thay vì cửa sổ ứng dụng",
    )
    parser.add_argument(
        "--no-auto-setup",
        action="store_true",
        help="không tự tạo config/persona hay tự cài WebView2/VB-Cable khi thiếu",
    )
    parser.add_argument(
        "--check-libs",
        action="store_true",
        help="kiểm tra các thư viện đi kèm (âm thanh, TTS, chụp màn hình) rồi thoát",
    )
    parser.add_argument(
        "--check-desktop",
        action="store_true",
        help="kiểm tra cửa sổ ứng dụng (pywebview/WebView2) rồi thoát",
    )
    parser.add_argument(
        "--check-overlay",
        action="store_true",
        help="mở thử cửa sổ vẽ màn hình rồi thoát (không cần âm thanh/API)",
    )
    parser.add_argument(
        "--check-screen",
        action="store_true",
        help="chụp thử 1 ảnh màn hình rồi thoát (không gửi API, không lưu file)",
    )
    parser.add_argument(
        "--check-ptt",
        action="store_true",
        help="kiểm tra cửa sổ foreground / SendInput cho tự giữ phím PTT",
    )
    args = parser.parse_args(argv)

    if args.check_libs:
        return _run_check_libs()

    if args.check_screen:
        return _run_check_screen()

    if args.check_ptt:
        return _run_check_ptt()

    if args.check_desktop:
        return _run_check_desktop()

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

    config_path = Path(args.config) if args.config else None
    auto_setup = _auto_setup_enabled(args.no_auto_setup)
    # --check chỉ kiểm tra, không tự tạo config/persona/token.
    first_run = (
        False
        if args.check
        else _prepare_user_files(config_path, auto_setup=auto_setup)
    )
    cfg = load_config(config_path)
    log_path = paths.logs_path(f"session-{time.strftime('%Y%m%d')}.jsonl")
    vat_logging.setup("INFO", path=log_path)
    if not args.check:
        _ensure_lan_token(cfg, config_path)

    if args.check:
        from vat.setup_check import main as check_main

        return check_main(["--config", args.config] if args.config else [])

    if args.offline:
        return _run_offline_mode(cfg, args, first_run=first_run, auto_setup=auto_setup)

    state = AppState(
        config=cfg,
        session=Session(cfg.gate),
        gate=Gate(cfg.may),
        config_path=config_path,
        cost=CostMeter(budget_usd=cfg.api.budget_usd),
        provider_factory=lambda c: build_provider(c).check(),
        provider_builder=build_provider,
        control_audit_path=paths.logs_path("control.jsonl"),
        first_run=bool(first_run),
        setup_auto=bool(first_run and auto_setup),
    )
    ensure_control(state)

    stop = threading.Event()
    ui_thread = None
    base_url = ""
    if not args.no_ui:
        base_url, _port = _start_dashboard(state, cfg)
        if cfg.ui.allow_lan and cfg.ui.token:
            print(f"Token LAN: {cfg.ui.token}")
        print(f"Dashboard: {base_url}")

    try:
        if not args.no_ui and not args.browser:
            return _run_desktop_app(cfg, state, base_url, stop, auto_setup=auto_setup)
        if not args.no_ui and base_url:
            from vat import desktop

            desktop.open_in_browser(_open_url_for_user(base_url, cfg))
        return _run_audio_main(cfg, state, stop)
    finally:
        stop.set()
        if state.control is not None:
            try:
                state.control.shutdown()
            except Exception:  # noqa: BLE001
                pass


def _run_offline_mode(
    cfg: AppConfig, args, *, first_run: bool = False, auto_setup: bool = False
) -> int:  # pragma: no cover
    """Start dashboard + keyboard loop."""
    import threading as _t

    state = AppState(
        config=cfg,
        session=Session(cfg.gate),
        gate=Gate(cfg.may),
        config_path=Path(args.config) if args.config else None,
        cost=CostMeter(budget_usd=cfg.api.budget_usd),
        provider_factory=lambda c: build_provider(c).check(),
        provider_builder=build_provider,
        control_audit_path=paths.logs_path("control.jsonl"),
        first_run=bool(first_run),
        setup_auto=bool(first_run and auto_setup),
    )
    control = ensure_control(state)
    stop = _t.Event()
    if not args.no_ui:
        base_url, _port = _start_dashboard(state, cfg)
        if cfg.ui.allow_lan and cfg.ui.token:
            print(f"Token LAN: {cfg.ui.token}")
        print(f"Dashboard: {base_url}")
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
        config_provider=lambda: state.config,
        control=control,
        memory=ensure_memory(state),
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
        control.shutdown()
    return 0


def _entry() -> int:
    """Entrypoint cho bản .exe không console: cấp stdio, bắt lỗi khởi động, ghi crash.log."""
    from vat import console

    try:
        console.ensure_runtime_stdio()
    except Exception:  # noqa: BLE001 - tiếp tục cả khi không cấp được stdio
        pass
    try:
        return main()
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001 - bản windowed không có console để thấy traceback
        detail = traceback.format_exc()
        crash_path = console.write_crash_log(detail)
        message = (
            "May gặp lỗi khi khởi động và phải đóng.\n\n"
            f"Chi tiết đã ghi vào: {crash_path or 'logs/crash.log'}\n"
            "Hãy gửi file đó khi báo lỗi."
        )
        try:
            print(detail, file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass
        console.native_message("May — lỗi khởi động", message, 0x10)
        return 1


if __name__ == "__main__":
    raise SystemExit(_entry())
