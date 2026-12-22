"""Dashboard cục bộ: xem transcript, sửa config, mute, ép nói, bypass."""

from __future__ import annotations

import secrets
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from vat.config import AppConfig, normalize_config, save_config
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
    match: dict = field(default_factory=_fresh_match)
    last_error: str = ""
    overlay_status: str = ""
    draw_clear_pending: bool = False

    def note_error(self, message: str, *, source: str = "") -> None:
        """Show a failure on the dashboard instead of only in the log file."""
        text = (message or "").strip()
        if not text:
            return
        self.last_error = text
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


def _config_to_public(cfg: AppConfig) -> dict:
    data = asdict(cfg)
    key_set = bool(data["api"].get("api_key"))
    data["api"]["api_key"] = ""
    data["api"]["api_key_set"] = key_set
    return data


def _merge_into(target, values: dict) -> None:
    known = {f.name for f in fields(target)}
    for key, value in values.items():
        if key in known:
            setattr(target, key, value)


def _apply_config_update(cfg: AppConfig, payload: dict) -> None:
    for section in ("api", "may", "audio", "ptt", "vision", "gate", "ui", "draw"):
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


    async def get_status(_request: Request) -> JSONResponse:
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
            }
        )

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
    ]
    app = Starlette(routes=routes)
    app.state.vat = state
    app.add_middleware(TokenGuard)
    return app
