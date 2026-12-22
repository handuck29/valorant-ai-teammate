"""Dịch vụ điều khiển máy: quyền, lập kế hoạch, thực thi tuần tự, dừng khẩn cấp.

Mọi lệnh (dashboard hay giọng nói) đều đi qua đây. Quyền được kiểm tra lại
trước từng bước; input bị chặn khi VALORANT đang foreground; mọi thao tác được
ghi audit (không ghi API key).
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

from vat.config import AppConfig
from vat.control.actions import PlanError, validate_action
from vat.control.desktop import DesktopBackend, DesktopError, create_backend
from vat.control.intent import detect_control_intent
from vat.control.permission import ControlPermission, PermissionSnapshot
from vat.control.planner import ControlPlan, DEFAULT_SAY, plan_command
from vat.providers.base import Provider
from vat.util.text import cap_words, tokens

# Các hành động gửi input vào cửa sổ đang focus.
INPUT_ACTIONS = {"type_text", "press_keys", "click", "move", "scroll"}


class ControlUnavailable(RuntimeError):
    """Backend điều khiển máy không dùng được trên máy này."""


class ControlBlocked(DesktopError):
    """Thao tác bị chặn vì an toàn (VALORANT foreground, hết quyền...)."""


@dataclass
class ControlStep:
    action: dict[str, Any]
    ok: bool = False
    detail: str = ""
    started_at: float = 0.0
    finished_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": dict(self.action),
            "ok": bool(self.ok),
            "detail": self.detail,
            "started_at": round(self.started_at, 3),
            "finished_at": round(self.finished_at, 3),
        }


@dataclass
class ControlJob:
    id: str
    text: str
    source: str
    status: str = "queued"
    say: str = ""
    error: str = ""
    steps: list[ControlStep] = field(default_factory=list)
    created_at: float = 0.0
    started_at: float = 0.0
    finished_at: float = 0.0
    finishing: bool = False

    @property
    def busy(self) -> bool:
        return self.status in ("queued", "running")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "source": self.source,
            "status": self.status,
            "say": self.say,
            "error": self.error,
            "steps": [s.to_dict() for s in self.steps],
            "created_at": round(self.created_at, 3),
            "started_at": round(self.started_at, 3),
            "finished_at": round(self.finished_at, 3),
        }


@dataclass(frozen=True)
class CommandResult:
    accepted: bool
    message: str
    reason: str = ""
    job: ControlJob | None = None


@dataclass(frozen=True)
class ControlReply:
    """Immediate spoken reply for a voice command (empty while job runs)."""

    say: str = ""
    handled: bool = True


class AgentPermissionClient:
    """Best-effort sync of the PC Agent permission over localhost HTTP."""

    def __init__(
        self,
        config_provider: Callable[[], AppConfig],
        *,
        app_dir: Callable[[], Path] | None = None,
        timeout_s: float = 0.5,
    ) -> None:
        self._config_provider = config_provider
        self._timeout_s = timeout_s
        if app_dir is None:
            from vat.paths import app_dir as _app_dir

            app_dir = _app_dir
        self._app_dir = app_dir

    def _token(self, cfg: AppConfig) -> str:
        name = (cfg.control.agent_token_file or "").strip()
        if not name:
            return ""
        path = Path(name)
        candidates = [path] if path.is_absolute() else [
            Path(self._app_dir()) / path,
            Path.cwd() / path,
        ]
        for candidate in candidates:
            try:
                text = candidate.read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if text:
                return text.split()[0]
        return ""

    def sync(self, enabled: bool, ttl_s: float | None = None) -> str:
        cfg = self._config_provider()
        url = (cfg.control.agent_url or "").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            return "off"
        token = self._token(cfg)
        if not token:
            return "no_token"
        body: dict[str, Any] = {"enabled": bool(enabled)}
        if enabled and ttl_s is not None:
            body["ttl_s"] = float(ttl_s)
        try:
            resp = httpx.post(
                f"{url}/api/permission",
                json=body,
                headers={"x-agent-token": token},
                timeout=self._timeout_s,
            )
        except Exception as exc:  # noqa: BLE001 - agent may not be running
            return f"unreachable: {type(exc).__name__}"
        if resp.status_code == 200:
            try:
                if resp.json().get("ok"):
                    return "ok"
            except Exception:
                pass
        return f"http_{resp.status_code}"


class ControlService:
    def __init__(
        self,
        *,
        permission: ControlPermission,
        config_provider: Callable[[], AppConfig],
        provider_getter: Callable[[], Provider],
        backend: DesktopBackend | None = None,
        persona_provider: Callable[[], str] | None = None,
        on_event: Callable[[str, str, str], None] | None = None,
        on_say: Callable[[str], None] | None = None,
        audit_path: Path | None = None,
        agent_sync: Callable[[bool, float | None], str] | None = None,
        agent_sync_async: bool = True,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.permission = permission
        self._config_provider = config_provider
        self._provider_getter = provider_getter
        self.backend = backend or create_backend()
        self._persona_provider = persona_provider or (lambda: "")
        self._on_event = on_event
        self._on_say = on_say
        self.audit_path = Path(audit_path) if audit_path is not None else None
        self._clock = clock
        self._agent_sync = (
            agent_sync or AgentPermissionClient(config_provider).sync
        )
        self._agent_sync_async = agent_sync_async
        self.agent_sync_status = "off"

        self._job_lock = threading.RLock()
        self._audit_lock = threading.Lock()
        self._job: ControlJob | None = None
        self._active_stop: threading.Event | None = None
        self._last_text = ""
        self._last_at = 0.0
        self._was_enabled = False
        self.last_error = ""

    # --- helpers ---------------------------------------------------------
    def _config(self) -> AppConfig:
        return self._config_provider()

    def _available(self) -> tuple[bool, str]:
        try:
            ok, why = self.backend.available()
            return bool(ok), str(why or "")
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)

    def _audit(self, event: str, **fields: Any) -> None:
        if self.audit_path is None:
            return
        record = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "event": event,
            **fields,
        }
        try:
            with self._audit_lock:
                self.audit_path.parent.mkdir(parents=True, exist_ok=True)
                with self.audit_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _emit(self, kind: str, text: str, note_text: str = "") -> None:
        clean = (text or "").strip()
        if not clean:
            return
        if kind == "error":
            self.last_error = clean
        if self._on_event is not None:
            try:
                self._on_event(kind, clean, note_text)
            except Exception:
                pass

    def _release(self) -> None:
        try:
            self.backend.release_all()
        except Exception:
            pass

    def _sync_agent(self, enabled: bool, ttl_s: float | None = None) -> None:
        self.agent_sync_status = "pending"
        if not self._agent_sync_async:
            try:
                self.agent_sync_status = self._agent_sync(bool(enabled), ttl_s)
            except Exception:
                self.agent_sync_status = "error"
            return

        def run() -> None:
            try:
                result = self._agent_sync(bool(enabled), ttl_s)
            except Exception:
                result = "error"
            self.agent_sync_status = str(result or "error")

        threading.Thread(target=run, name="vat-agent-sync", daemon=True).start()

    def _effective_snapshot(self) -> PermissionSnapshot:
        snap = self.permission.snapshot()
        if self._was_enabled and not snap.enabled:
            self._handle_expired(snap)
        self._was_enabled = snap.enabled
        return snap

    def _handle_expired(self, snap: PermissionSnapshot) -> None:
        if self._active_stop is not None:
            self._active_stop.set()
        self._release()
        cancelled = self._cancel_job("Hết thời hạn — đã dừng điều khiển máy.")
        self._sync_agent(False)
        self._audit("permission_expired", reason=snap.reason)
        if not cancelled:
            self._emit(
                "info", "Hết thời hạn — quyền điều khiển máy đã tự tắt.", "control"
            )

    def _cancel_job(self, message: str) -> bool:
        with self._job_lock:
            job = self._job
            if job is None or not job.busy or job.finishing:
                return False
            job.status = "stopped"
            job.say = message
            job.finished_at = self._clock()
        self._emit("may", message, "control")
        return True

    # --- permission ------------------------------------------------------
    def set_permission(
        self,
        enabled: bool,
        *,
        reason: str = "",
        ttl_s: float | None = None,
        emergency: bool = False,
    ) -> PermissionSnapshot:
        if enabled:
            avail, why = self._available()
            if not avail:
                raise ControlUnavailable(why or "Điều khiển máy không khả dụng.")
            if ttl_s is None:
                try:
                    minutes = float(self._config().control.session_minutes or 15.0)
                except Exception:  # noqa: BLE001 - fall back to the safe default
                    minutes = 15.0
                if minutes != minutes:  # NaN
                    minutes = 15.0
                ttl_s = max(1.0, min(120.0, minutes)) * 60.0
            snap = self.permission.set(
                True, reason=reason or "Bật từ dashboard", ttl_s=ttl_s
            )
            self._was_enabled = True
            # Re-enabling while a job is running must not orphan its stop
            # event: the emergency Stop button has to keep cancelling it.
            with self._job_lock:
                busy = bool(self._job and self._job.busy)
            if not busy or self._active_stop is None:
                self._active_stop = threading.Event()
            self._last_text = ""
            self._last_at = 0.0
            self.last_error = ""
            self._sync_agent(True, snap.remaining_s)
            self._audit(
                "permission_on",
                reason=snap.reason,
                expires_in_s=round(snap.remaining_s, 1),
            )
            return snap

        if self._active_stop is not None:
            self._active_stop.set()
        self._release()
        snap = self.permission.set(False, reason=reason or "Tắt từ dashboard")
        self._was_enabled = False
        if emergency:
            message = "Đã dừng khẩn cấp và tắt quyền điều khiển máy."
        else:
            message = "Đã tắt quyền điều khiển máy."
        self._cancel_job(message)
        self._sync_agent(False)
        self._audit("stop" if emergency else "permission_off", reason=snap.reason)
        return snap

    def stop(self, reason: str = "Dừng khẩn cấp") -> PermissionSnapshot:
        return self.set_permission(False, reason=reason, emergency=True)

    def shutdown(self) -> None:
        """App is closing: release input and turn the permission off."""
        try:
            if self.permission.snapshot().enabled:
                self.set_permission(False, reason="Ứng dụng tắt")
            else:
                if self._active_stop is not None:
                    self._active_stop.set()
                self._release()
        except Exception:
            pass

    # --- commands --------------------------------------------------------
    def handle_command(self, text: str, *, source: str = "dashboard") -> CommandResult:
        clean = " ".join(str(text or "").split())[:500]
        if not clean:
            return CommandResult(False, "Thiếu lệnh.", "empty")

        snap = self._effective_snapshot()
        if not snap.enabled:
            return CommandResult(
                False,
                "Quyền điều khiển máy đang tắt. Bật công tắc trong dashboard trước.",
                "disabled",
            )
        avail, why = self._available()
        if not avail:
            return CommandResult(False, why or "Điều khiển máy không khả dụng.", "unavailable")

        cfg = self._config()
        if source == "voice" and not cfg.control.allow_voice:
            return CommandResult(False, "Đang tắt lệnh điều khiển bằng giọng nói.", "voice_off")

        now = self._clock()
        norm = " ".join(tokens(clean))
        with self._job_lock:
            if self._job is not None and self._job.busy:
                return CommandResult(
                    False,
                    "May đang thực hiện lệnh khác — chờ xong hoặc bấm Dừng khẩn cấp.",
                    "busy",
                )
            if norm and norm == self._last_text and (now - self._last_at) < 2.0:
                return CommandResult(False, "Vừa nhận lệnh này rồi.", "duplicate")
            self._last_text = norm
            self._last_at = now
            stop_event = self._active_stop or threading.Event()
            self._active_stop = stop_event
            job = ControlJob(
                id=secrets.token_hex(4),
                text=clean,
                source=source,
                created_at=now,
            )
            self._job = job
            thread = threading.Thread(
                target=self._run_job,
                args=(job, clean, stop_event),
                name="vat-control",
                daemon=True,
            )
        thread.start()
        return CommandResult(True, "Đang thực hiện.", "started", job)

    def handle_voice(self, text: str, *, gate) -> ControlReply | None:
        """Intercept a spoken control command addressed to May by name.

        Returns None to let the normal chat pipeline handle the utterance.
        """
        intent = detect_control_intent(text)
        if intent is None:
            return None
        check = gate.check(text)
        if not check.triggered:
            return None

        if intent.kind == "stop":
            snap = self._effective_snapshot()
            with self._job_lock:
                busy = bool(self._job and self._job.busy)
            if not snap.enabled and not busy and intent.matched not in (
                "dung dieu khien",
                "dung lai dieu khien",
                "dung khan cap",
                "tat quyen dieu khien",
                "tat dieu khien",
                "tat quyen may",
                "ngung dieu khien",
                "huy lenh dieu khien",
                "stop control",
                "stop now",
                "emergency stop",
                "stop dung lai",
            ):
                return None
            self.stop("Lệnh thoại dừng khẩn cấp")
            return ControlReply("Đã dừng và tắt quyền điều khiển máy.")

        if check.reason not in ("name", "identity"):
            return None

        if intent.kind == "enable":
            return ControlReply(
                "Mở dashboard để bật quyền điều khiển máy nhé. "
                "Mình không tự bật bằng giọng nói."
            )

        snap = self._effective_snapshot()
        if not snap.enabled:
            return ControlReply(
                "Quyền điều khiển máy đang tắt. Mở dashboard để bật nhé."
            )
        cfg = self._config()
        if not cfg.control.allow_voice:
            return ControlReply("Mình đang tắt lệnh điều khiển bằng giọng nói.")

        result = self.handle_command(text, source="voice")
        if not result.accepted:
            return ControlReply(result.message)
        # The worker will speak the final `say` when the job finishes.
        return ControlReply("")

    def _run_job(
        self, job: ControlJob, text: str, stop_event: threading.Event
    ) -> None:
        job.started_at = self._clock()
        with self._job_lock:
            if job.status == "queued":
                job.status = "running"
        try:
            cfg = self._config()
            if not self._effective_snapshot().enabled:
                self._finish_job(job, "stopped", "Quyền điều khiển đã tắt.")
                return
            try:
                provider = self._provider_getter()
                persona = self._persona_provider()
            except Exception as exc:  # noqa: BLE001
                self._finish_job(
                    job, "error", DEFAULT_SAY, error=f"Không lấy được provider: {exc}"
                )
                return

            plan: ControlPlan = plan_command(
                provider,
                text,
                persona=persona,
                ai_name=str(getattr(cfg.may, "name", "may") or "may").capitalize(),
                max_steps=int(getattr(cfg.control, "max_steps", 6) or 6),
            )
            if plan.error and not plan.actions:
                self._finish_job(
                    job,
                    "error",
                    cap_words(plan.say or DEFAULT_SAY, 15),
                    error=plan.error,
                )
                return
            if not plan.actions:
                self._finish_job(job, "done", cap_words(plan.say or "", 15))
                return

            delay_s = max(0, int(getattr(cfg.control, "step_delay_ms", 250) or 0)) / 1000.0
            for index, raw_action in enumerate(plan.actions):
                if stop_event.is_set():
                    self._finish_job(job, "stopped", "Đã dừng điều khiển máy.")
                    return
                if not self._effective_snapshot().enabled:
                    self._finish_job(job, "stopped", "Quyền điều khiển đã tắt.")
                    return
                if index > 0 and delay_s > 0 and stop_event.wait(delay_s):
                    self._finish_job(job, "stopped", "Đã dừng điều khiển máy.")
                    return
                try:
                    action = validate_action(raw_action)
                except PlanError as exc:
                    self._finish_job(
                        job, "error", "Lệnh này mình chưa làm được.", error=str(exc)
                    )
                    return
                step = ControlStep(action=action, started_at=self._clock())
                job.steps.append(step)
                try:
                    detail = self._execute(action, cfg, stop_event)
                    step.ok = True
                    step.detail = detail
                except Exception as exc:  # noqa: BLE001 - stop on first failed step
                    step.ok = False
                    step.detail = str(exc)
                    step.finished_at = self._clock()
                    self._finish_job(
                        job,
                        "stopped" if stop_event.is_set() else "error",
                        cap_words(
                            "Mình dừng lại: " + str(exc),
                            15,
                        ),
                        error=str(exc),
                    )
                    return
                step.finished_at = self._clock()

            done_say = cap_words(plan.say or f"Xong {len(plan.actions)} thao tác.", 15)
            self._finish_job(job, "done", done_say)
        except Exception as exc:  # noqa: BLE001 - never kill the worker silently
            self._finish_job(
                job, "error", "Mình gặp lỗi khi điều khiển máy.", error=str(exc)
            )

    def _finish_job(
        self,
        job: ControlJob,
        status: str,
        say: str,
        *,
        error: str = "",
    ) -> None:
        with self._job_lock:
            if job.status == "stopped" or job.finishing:
                return
            job.finishing = True
            job.say = (say or "").strip()
            job.error = error
            job.finished_at = self._clock()

        # Emit transcript, speak, and write the audit record *before* flipping
        # the status to done/error: a poller that sees the job finished must
        # also see its transcript/audit side effects already in place, and a
        # stop request can no longer cancel a job whose actions have all run.
        try:
            if status == "error":
                self._emit("error", error or job.say, "control")
            if job.say:
                self._emit("may", job.say, "control")
            if (
                job.source == "voice"
                and status in ("done", "error")
                and job.say
                and self._on_say is not None
            ):
                try:
                    self._on_say(job.say)
                except Exception:
                    pass

            self._audit(
                "command",
                id=job.id,
                source=job.source,
                text=job.text,
                status=status,
                say=job.say,
                error=job.error,
                steps=[s.to_dict() for s in job.steps],
            )
        finally:
            with self._job_lock:
                job.finishing = False
                job.status = status

    def _execute(
        self, action: dict[str, Any], cfg: AppConfig, stop_event: threading.Event
    ) -> str:
        kind = action["type"]
        if kind in INPUT_ACTIONS and bool(getattr(cfg.control, "block_in_valorant", True)):
            try:
                foreground = self.backend.foreground_process()
            except Exception:
                foreground = ""
            if _is_valorant(foreground):
                raise ControlBlocked(
                    "VALORANT đang foreground — không gửi phím/chuột vào game."
                )

        if kind == "wait":
            seconds = float(action.get("seconds", 0.5))
            if stop_event.wait(seconds):
                raise ControlBlocked("Đã dừng.")
            return f"Đã chờ {seconds:g} giây"
        if kind == "open_app":
            return self.backend.open_app(action["app"])
        if kind == "open_url":
            return self.backend.open_url(action["url"])
        if kind == "type_text":
            return self.backend.type_text(action["text"])
        if kind == "press_keys":
            return self.backend.press_keys(action["keys"])
        if kind == "click":
            return self.backend.click(
                int(action["x"]),
                int(action["y"]),
                button=str(action.get("button", "left")),
                clicks=int(action.get("clicks", 1)),
            )
        if kind == "move":
            return self.backend.move(int(action["x"]), int(action["y"]))
        if kind == "scroll":
            return self.backend.scroll(int(action["amount"]))
        raise PlanError(f"Loại thao tác '{kind}' không được phép.")

    # --- status ----------------------------------------------------------
    def status(self) -> dict[str, Any]:
        snap = self._effective_snapshot()
        avail, why = self._available()
        with self._job_lock:
            job = self._job
            job_data = job.to_dict() if job is not None else None
            busy = bool(job and job.busy)
        return {
            "enabled": snap.enabled,
            "remaining_s": round(snap.remaining_s, 1),
            "expires_at": round(snap.expires_at, 3),
            "reason": snap.reason,
            "available": avail,
            "available_reason": why,
            "backend": getattr(self.backend, "name", "unknown"),
            "busy": busy,
            "job": job_data,
            "agent_sync": self.agent_sync_status,
            "last_error": self.last_error,
        }


def _is_valorant(path: str) -> bool:
    from vat.audio.ptt import process_name_matches_valorant

    return process_name_matches_valorant(path)
