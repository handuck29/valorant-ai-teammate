"""Dashboard cục bộ: xem transcript, sửa config, mute, ép nói, bypass."""

from __future__ import annotations

import copy
import secrets
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Callable

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from vat.config import AppConfig, normalize_config, save_config
from vat import paths
from vat.control.permission import ControlPermission
from vat.control.service import ControlService, ControlUnavailable
from vat.memory import MemoryRejected, MemoryStore
from vat.pipeline.gate import Gate
from vat.pipeline.session import CostMeter, Session

STATIC_DIR = Path(__file__).parent / "static"

DEFAULT_MATCH = {"map_name": "", "side": "", "score": "", "round_no": 0}


def _fresh_match() -> dict:
    return dict(DEFAULT_MATCH)


@dataclass
class AppState:
    config: AppConfig
    session: Session
    gate: Gate
    transcript: list[dict] = field(default_factory=list)
    forced_says: list[str] = field(default_factory=list)
    intro_pending: bool = False
    bypass: bool = False
    cost: CostMeter = field(default_factory=CostMeter)
    engine: str = ""
    config_path: Path | None = None
    audio_status: str = ""
    provider_factory: object | None = None
    provider_builder: Callable[[AppConfig], object] | None = None
    match: dict = field(default_factory=_fresh_match)
    last_error: str = ""
    last_error_source: str = ""
    overlay_status: str = ""
    draw_clear_pending: bool = False
    control: ControlService | None = None
    memory: MemoryStore | None = None
    control_provider_getter: Callable[[], object] | None = None
    control_audit_path: Path | None = None
    say_sink: Callable[[str], None] | None = None
    # Auto-setup (config/persona/WebView2/VB-Cable) shown in the dashboard.
    setup_job: dict | None = None
    setup_auto: bool = False
    first_run: bool = False

    def note_error(self, message: str, *, source: str = "") -> None:
        """Show a failure on the dashboard instead of only in the log file.

        Repeating the same error while it is still active must not append a
        new transcript row every utterance/reply (game audio triggers STT
        constantly, so a missing fallback used to flood the dashboard).
        """
        text = (message or "").strip()
        if not text:
            return
        if text == self.last_error:
            return
        self.last_error = text
        self.last_error_source = source
        self.transcript.append(
            {
                "ts": time.strftime("%H:%M:%S"),
                "kind": "error",
                "source": source,
                "text": text,
                "note": "",
            }
        )
        del self.transcript[:-200]

    def clear_error(self, *, source: str = "") -> None:
        """Clear the active error badge after a component recovers.

        With ``source`` set, only clear failures attributed to that component so
        a successful STT does not hide an unrelated TTS/audio error.
        """
        if not self.last_error:
            return
        if source and self.last_error_source != source:
            return
        self.last_error = ""
        self.last_error_source = ""


def _config_to_public(cfg: AppConfig) -> dict:
    data = asdict(cfg)
    key_set = bool(data["api"].get("api_key"))
    data["api"]["api_key"] = ""
    data["api"]["api_key_set"] = key_set
    token_set = bool(data["ui"].get("token"))
    data["ui"]["token"] = ""
    data["ui"]["token_set"] = token_set
    return data


def _merge_into(target, values: dict) -> None:
    known = {f.name for f in fields(target)}
    for key, value in values.items():
        if key in known:
            setattr(target, key, value)


def _redact_secrets(text: object, *values: object) -> str:
    """Keep API keys out of dashboard responses, even if a provider echoes one."""
    out = str(text or "")
    for value in values:
        secret = str(value or "").strip()
        if secret:
            out = out.replace(secret, "***")
    return out


def _config_for_provider_request(state: AppState, body: dict) -> AppConfig:
    """Copy live config and let the dashboard test an unsaved Base URL/key."""
    cfg = copy.deepcopy(state.config)
    base_url = body.get("base_url")
    if isinstance(base_url, str):
        cfg.api.base_url = base_url.strip()
    api_key = body.get("api_key")
    if isinstance(api_key, str) and api_key.strip():
        cfg.api.api_key = api_key.strip()
    return cfg


def _provider_from_config(state: AppState, cfg: AppConfig):
    builder = state.provider_builder
    if builder is not None:
        return builder(cfg)
    from vat.providers.openai_compat import OpenAICompatProvider

    return OpenAICompatProvider(
        cfg.api.base_url,
        cfg.api.api_key,
        chat_model=cfg.api.chat_model,
        stt_model=cfg.api.stt_model,
        tts_model=cfg.api.tts_model,
        timeout_s=cfg.api.timeout_s,
    )


def _default_control_provider(state: AppState):
    def get():
        cfg = state.config
        from vat.providers.openai_compat import OpenAICompatProvider

        return OpenAICompatProvider(
            cfg.api.base_url,
            cfg.api.api_key,
            chat_model=cfg.api.chat_model,
            stt_model=cfg.api.stt_model,
            tts_model=cfg.api.tts_model,
            timeout_s=cfg.api.timeout_s,
        )

    return get


def ensure_control(state: AppState) -> ControlService:
    """Create the single server-side control service (permission starts OFF)."""
    if state.control is not None:
        return state.control

    def on_event(kind: str, text: str, note: str) -> None:
        if kind == "error":
            state.note_error(text, source="control")
            return
        state.transcript.append(
            {
                "ts": time.strftime("%H:%M:%S"),
                "kind": kind,
                "source": "control",
                "text": text,
                "note": note,
            }
        )
        del state.transcript[:-200]

    def on_say(text: str) -> None:
        sink = state.say_sink
        if sink is not None:
            sink(text)

    state.control = ControlService(
        permission=ControlPermission(),
        config_provider=lambda: state.config,
        provider_getter=state.control_provider_getter or _default_control_provider(state),
        on_event=on_event,
        on_say=on_say,
        audit_path=state.control_audit_path,
    )
    return state.control


def ensure_memory(state: AppState) -> MemoryStore:
    """Single local long-term memory store for this app instance."""
    if state.memory is None:
        base = state.config_path.parent if state.config_path is not None else paths.app_dir()
        state.memory = MemoryStore(
            Path(base) / "memory.json",
            max_notes=int(getattr(state.config.memory, "max_notes", 40) or 40),
        )
    try:
        state.memory.set_max_notes(getattr(state.config.memory, "max_notes", 40))
    except Exception:  # noqa: BLE001 - keep serving dashboard even if disk is read-only
        pass
    return state.memory


def _memory_payload(state: AppState, store: MemoryStore) -> dict:
    cfg = state.config.memory
    notes = store.notes()
    return {
        "enabled": bool(cfg.enabled),
        "max_notes": int(cfg.max_notes),
        "count": len(notes),
        "notes": notes,
    }


def _control_limits(cfg: AppConfig) -> dict:
    c = cfg.control
    return {
        "session_minutes": c.session_minutes,
        "max_steps": c.max_steps,
        "step_delay_ms": c.step_delay_ms,
        "screen_feedback": c.screen_feedback,
        "settle_ms": c.settle_ms,
        "allow_files": c.allow_files,
        "allow_voice": c.allow_voice,
        "block_in_valorant": c.block_in_valorant,
    }


def _apply_config_update(cfg: AppConfig, payload: dict) -> None:
    for section in (
        "api",
        "may",
        "audio",
        "ptt",
        "vision",
        "gate",
        "ui",
        "draw",
        "control",
        "memory",
    ):
        values = payload.get(section)
        if not isinstance(values, dict):
            continue
        values = dict(values)
        if section == "api" and not values.get("api_key"):
            values.pop("api_key", None)
        if section == "ui" and values.get("token") == "":
            values.pop("token", None)
        _merge_into(getattr(cfg, section), values)
    if isinstance(payload.get("watchdog"), bool):
        cfg.watchdog = payload["watchdog"]
    normalize_config(cfg)


class TokenGuard(BaseHTTPMiddleware):
    """When exposed on LAN, every mutating request needs the console token."""

    async def dispatch(self, request: Request, call_next):
        state: AppState = request.app.state.vat
        if (
            state.config.ui.allow_lan
            and request.method not in ("GET", "HEAD", "OPTIONS")
            and request.url.path.startswith("/api/")
        ):
            supplied = request.headers.get("x-vat-token", "")
            if not state.config.ui.token or not secrets.compare_digest(
                supplied, state.config.ui.token
            ):
                return JSONResponse({"error": "Cần token truy cập"}, status_code=401)
        return await call_next(request)


def create_app(state: AppState) -> Starlette:
    async def index(_request: Request) -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html)

    async def get_config(_request: Request) -> JSONResponse:
        return JSONResponse(_config_to_public(state.config))

    async def post_config(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        _apply_config_update(state.config, payload)
        if state.config.ui.allow_lan and not state.config.ui.token:
            state.config.ui.token = secrets.token_urlsafe(16)
        path = state.config_path or (Path.cwd() / "config.toml")
        save_config(state.config, path)
        state.gate.set_context(
            agent=state.config.may.agent,
            nickname=state.config.may.nickname,
            teammates=state.config.may.teammates,
        )
        return JSONResponse(_config_to_public(state.config))

    async def post_mute(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        muted = bool(body.get("muted", True))
        state.session.set_muted(muted)
        return JSONResponse({"muted": state.session.muted})

    async def post_say(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        topic = str(body.get("topic", "") or "").strip()
        if topic:
            state.forced_says.append(topic)
            return JSONResponse({"queued": True})
        return JSONResponse({"queued": False, "error": "Thiếu chủ đề"}, status_code=400)

    async def post_bypass(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        state.bypass = bool(body.get("bypass", True))
        return JSONResponse({"bypass": state.bypass})

    async def post_draw_clear(_request: Request) -> JSONResponse:
        state.draw_clear_pending = True
        return JSONResponse({"ok": True})

    async def get_context(_request: Request) -> JSONResponse:
        return JSONResponse(dict(state.match))

    async def post_context(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if isinstance(body, dict):
            for key in ("map_name", "side", "score"):
                if key in body:
                    state.match[key] = str(body.get(key) or "").strip()[:60]
            if "round_no" in body:
                try:
                    state.match["round_no"] = max(0, int(body.get("round_no") or 0))
                except (TypeError, ValueError):
                    state.match["round_no"] = 0
        return JSONResponse(dict(state.match))

    async def post_round(_request: Request) -> JSONResponse:
        state.session.begin_round()
        state.match["round_no"] = int(state.match.get("round_no", 0) or 0) + 1
        return JSONResponse({"ok": True, "round_no": state.match["round_no"]})

    async def post_match(_request: Request) -> JSONResponse:
        state.session.begin_match()
        state.intro_pending = True
        state.match["round_no"] = 1
        return JSONResponse({"ok": True, "intro_pending": True})

    async def get_transcript(_request: Request) -> JSONResponse:
        return JSONResponse(state.transcript[-200:])

    async def post_check(_request: Request) -> JSONResponse:
        checker = state.provider_factory
        if checker is None:
            return JSONResponse({"ok": False, "detail": "chưa cấu hình provider"})
        try:
            status = checker(state.config)
        except Exception as exc:  # noqa: BLE001 - report, never crash the dashboard
            return JSONResponse({"ok": False, "detail": str(exc)})
        detail = f"{status.detail}; stt={'có' if status.stt else 'không'}, tts={'có' if status.tts else 'không'}"
        return JSONResponse(
            {
                "ok": bool(status.chat),
                "detail": detail,
                "models": status.models[:40],
            }
        )

    async def post_models(request: Request) -> JSONResponse:
        """Scan /models using the Base URL/key currently typed in the form."""
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        cfg = _config_for_provider_request(state, body)
        try:
            provider = _provider_from_config(state, cfg)
            list_fn = getattr(provider, "list_models", None)
            if not callable(list_fn):
                return JSONResponse(
                    {
                        "ok": False,
                        "models": [],
                        "count": 0,
                        "detail": "Provider hiện tại không hỗ trợ quét danh sách model.",
                    }
                )
            models = list_fn()
        except Exception as exc:  # noqa: BLE001 - report, never crash the dashboard
            return JSONResponse(
                {
                    "ok": False,
                    "models": [],
                    "count": 0,
                    "detail": _redact_secrets(
                        exc, state.config.api.api_key, body.get("api_key")
                    ),
                }
            )
        if not isinstance(models, list):
            models = list(models)
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in models:
            name = str(item or "").strip()
            if name and name not in seen:
                seen.add(name)
                cleaned.append(name)
        return JSONResponse(
            {
                "ok": True,
                "models": cleaned,
                "count": len(cleaned),
                "detail": f"{len(cleaned)} model",
            }
        )

    async def post_model_check(request: Request) -> JSONResponse:
        """Live-test one selected model (tiny request, minimal tokens/cost)."""
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        cfg = _config_for_provider_request(state, body)
        kind = str(body.get("kind") or "chat").strip().lower()
        if kind not in ("chat", "vision", "stt", "tts"):
            return JSONResponse(
                {
                    "ok": False,
                    "kind": kind,
                    "detail": f"Loại model không hợp lệ: {kind}",
                }
            )
        model = str(body.get("model") or "").strip()
        if kind == "vision" and not model:
            model = (cfg.vision.model or cfg.api.chat_model or "").strip()
        if not model:
            return JSONResponse(
                {
                    "ok": False,
                    "kind": kind,
                    "model": "",
                    "detail": "Chưa chọn model để kiểm tra.",
                }
            )
        voice = str(body.get("voice") or cfg.api.tts_voice or "alloy")
        try:
            provider = _provider_from_config(state, cfg)
            checker = getattr(provider, "check_model", None)
            if not callable(checker):
                return JSONResponse(
                    {
                        "ok": False,
                        "kind": kind,
                        "model": model,
                        "detail": "Provider hiện tại không hỗ trợ kiểm tra model.",
                    }
                )
            result = checker(model, kind=kind, voice=voice)
        except Exception as exc:  # noqa: BLE001 - report, never crash the dashboard
            return JSONResponse(
                {
                    "ok": False,
                    "kind": kind,
                    "model": model,
                    "detail": _redact_secrets(
                        exc, state.config.api.api_key, body.get("api_key")
                    ),
                }
            )
        ok = bool(getattr(result, "ok", False))
        detail = _redact_secrets(
            getattr(result, "detail", ""),
            state.config.api.api_key,
            body.get("api_key"),
        ).strip()
        try:
            latency_ms = int(getattr(result, "latency_ms", 0) or 0)
        except (TypeError, ValueError):
            latency_ms = 0
        if not detail:
            detail = "Model hoạt động." if ok else "Không kiểm tra được model."
        if latency_ms > 0:
            detail = f"{detail} ({latency_ms} ms)"
        return JSONResponse(
            {
                "ok": ok,
                "kind": kind,
                "model": model,
                "detail": detail,
                "latency_ms": latency_ms,
            }
        )

    async def get_status(_request: Request) -> JSONResponse:
        control = ensure_control(state)
        memory = ensure_memory(state)
        memory_count = len(memory.notes())
        return JSONResponse(
            {
                "muted": state.session.muted,
                "bypass": state.bypass,
                "cost_usd": round(state.cost.total, 6),
                "budget_usd": state.cost.budget_usd,
                "engine": state.engine,
                "audio": state.audio_status,
                "overlay": state.overlay_status,
                "draw_enabled": bool(state.config.draw.enabled),
                "vision_enabled": bool(state.config.vision.enabled),
                "vision_model": state.config.vision.model,
                "ptt_enabled": bool(state.config.ptt.enabled),
                "ptt_key": state.config.ptt.key,
                "monitor_cable": bool(state.config.audio.monitor_cable),
                "lan_token_required": state.config.ui.allow_lan,
                "last_error": state.last_error,
                "control": control.status(),
                "control_limits": _control_limits(state.config),
                "memory_enabled": bool(state.config.memory.enabled),
                "memory_count": memory_count,
                "memory_max_notes": int(state.config.memory.max_notes),
            }
        )

    async def get_memory(_request: Request) -> JSONResponse:
        store = ensure_memory(state)
        payload = _memory_payload(state, store)
        payload["ok"] = True
        return JSONResponse(payload)

    async def post_memory(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        store = ensure_memory(state)
        text = body.get("text", "")
        note_id = str(body.get("id", "") or "").strip()
        kind = body.get("kind") if "kind" in body else None
        try:
            if note_id:
                note = store.update(note_id, text, kind=kind)
                if note is None:
                    return JSONResponse(
                        {"ok": False, "error": "Không tìm thấy ghi nhớ."},
                        status_code=404,
                    )
            else:
                note = store.add(text, kind=kind or "fact", source="manual")
        except MemoryRejected as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except OSError:
            return JSONResponse(
                {"ok": False, "error": "Không ghi được memory.json."},
                status_code=500,
            )
        return JSONResponse(
            {"ok": True, "note": note, **_memory_payload(state, store)}
        )

    async def post_memory_delete(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        store = ensure_memory(state)
        try:
            if bool(body.get("all")):
                removed = store.clear()
                return JSONResponse(
                    {"ok": True, "removed": removed, **_memory_payload(state, store)}
                )
            note_id = str(body.get("id", "") or "").strip()
            if not note_id:
                return JSONResponse(
                    {"ok": False, "error": "Thiếu id ghi nhớ."}, status_code=400
                )
            if not store.delete(note_id):
                return JSONResponse(
                    {"ok": False, "error": "Không tìm thấy ghi nhớ."},
                    status_code=404,
                )
        except OSError:
            return JSONResponse(
                {"ok": False, "error": "Không ghi được memory.json."},
                status_code=500,
            )
        return JSONResponse({"ok": True, **_memory_payload(state, store)})

    async def get_setup_status(_request: Request) -> JSONResponse:
        from vat import bootstrap

        return JSONResponse(bootstrap.collect_setup_status(state))

    async def post_setup_install(request: Request) -> JSONResponse:
        from vat import bootstrap

        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        item = str(body.get("item", "auto") or "auto").strip().lower()
        if item not in ("", "auto", "all", *bootstrap.STEP_LABELS):
            return JSONResponse(
                {"ok": False, "error": f"Mục cài đặt không hợp lệ: {item!r}"},
                status_code=400,
            )
        started, message = bootstrap.start_setup_install(state, item or "auto")
        payload = bootstrap.collect_setup_status(state)
        payload["ok"] = started
        payload["message"] = message
        if not started and "Đang cài đặt" in message:
            return JSONResponse(payload, status_code=409)
        if not started:
            payload["error"] = message
            return JSONResponse(payload, status_code=400)
        return JSONResponse(payload)

    async def get_control(_request: Request) -> JSONResponse:
        control = ensure_control(state)
        return JSONResponse(
            {
                **control.status(),
                "limits": _control_limits(state.config),
                "config_path": str(state.config_path) if state.config_path else "",
            }
        )

    async def get_control_screen(request: Request) -> Response:
        # Read-only but sensitive (a JPEG of the screen), so when the dashboard
        # is exposed on LAN it needs the same token as mutating requests.
        if state.config.ui.allow_lan:
            supplied = request.headers.get("x-vat-token", "")
            if not state.config.ui.token or not secrets.compare_digest(
                supplied.encode("utf-8", "ignore"),
                state.config.ui.token.encode("utf-8", "ignore"),
            ):
                return JSONResponse(
                    {"error": "Cần token truy cập"},
                    status_code=401,
                    headers={"Cache-Control": "no-store"},
                )
        control = ensure_control(state)
        # `status()` also evaluates TTL expiry, which clears the RAM buffer.
        if not control.status()["enabled"]:
            jpeg = None
        else:
            jpeg = control.latest_screen()
        if not jpeg:
            return JSONResponse(
                {"error": "Chưa có ảnh màn hình"},
                status_code=404,
                headers={"Cache-Control": "no-store"},
            )
        return Response(
            jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"}
        )

    async def post_control_permission(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            return JSONResponse(
                {"ok": False, "error": "Cần 'enabled' là true hoặc false"},
                status_code=400,
            )
        control = ensure_control(state)
        try:
            control.set_permission(
                enabled,
                reason="Bật từ dashboard" if enabled else "Tắt từ dashboard",
            )
        except ControlUnavailable as exc:
            return JSONResponse(
                {
                    "ok": False,
                    "error": str(exc),
                    **control.status(),
                    "limits": _control_limits(state.config),
                },
                status_code=409,
            )
        return JSONResponse(
            {
                "ok": True,
                "message": "Đã bật quyền điều khiển máy."
                if enabled
                else "Đã tắt quyền điều khiển máy.",
                **control.status(),
                "limits": _control_limits(state.config),
            }
        )

    async def post_control_stop(_request: Request) -> JSONResponse:
        control = ensure_control(state)
        control.stop("Dừng khẩn cấp từ dashboard")
        return JSONResponse(
            {
                "ok": True,
                "message": "Đã dừng khẩn cấp và tắt quyền điều khiển máy.",
                **control.status(),
                "limits": _control_limits(state.config),
            }
        )

    async def post_control_command(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        text = str(body.get("text", "") or "").strip()[:500]
        if not text:
            return JSONResponse({"ok": False, "error": "Thiếu lệnh"}, status_code=400)
        control = ensure_control(state)
        result = control.handle_command(text, source="dashboard")
        status = control.status()
        payload = {
            **status,
            "ok": result.accepted,
            "message": result.message,
            "reason": result.reason,
            "limits": _control_limits(state.config),
        }
        if not result.accepted:
            payload["error"] = result.message
            code = 400 if result.reason == "empty" else 403 if result.reason == "disabled" else 409
            return JSONResponse(payload, status_code=code)
        return JSONResponse(payload)

    routes = [
        Route("/", index),
        Route("/api/config", get_config, methods=["GET"]),
        Route("/api/config", post_config, methods=["POST"]),
        Route("/api/mute", post_mute, methods=["POST"]),
        Route("/api/say", post_say, methods=["POST"]),
        Route("/api/bypass", post_bypass, methods=["POST"]),
        Route("/api/draw/clear", post_draw_clear, methods=["POST"]),
        Route("/api/context", get_context, methods=["GET"]),
        Route("/api/context", post_context, methods=["POST"]),
        Route("/api/round", post_round, methods=["POST"]),
        Route("/api/match", post_match, methods=["POST"]),
        Route("/api/transcript", get_transcript, methods=["GET"]),
        Route("/api/status", get_status, methods=["GET"]),
        Route("/api/check", post_check, methods=["POST"]),
        Route("/api/models", post_models, methods=["POST"]),
        Route("/api/models/check", post_model_check, methods=["POST"]),
        Route("/api/setup/status", get_setup_status, methods=["GET"]),
        Route("/api/setup/install", post_setup_install, methods=["POST"]),
        Route("/api/control", get_control, methods=["GET"]),
        Route("/api/control/screen", get_control_screen, methods=["GET"]),
        Route("/api/control/permission", post_control_permission, methods=["POST"]),
        Route("/api/control/stop", post_control_stop, methods=["POST"]),
        Route("/api/control/command", post_control_command, methods=["POST"]),
        Route("/api/memory", get_memory, methods=["GET"]),
        Route("/api/memory", post_memory, methods=["POST"]),
        Route("/api/memory/delete", post_memory_delete, methods=["POST"]),
    ]
    app = Starlette(routes=routes)
    app.state.vat = state
    app.add_middleware(TokenGuard)
    return app
