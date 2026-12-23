"""Khuôn mẫu và kiểm tra an toàn cho một kế hoạch điều khiển máy.

LLM chỉ được đề xuất các hành động trong danh sách trắng này; mọi thứ khác
(shell, sửa file ngoài workspace, URL lạ, phím lạ, tổ hợp nguy hiểm, toạ độ
ngoài màn hình) bị từ chối trước khi chạm tới backend.
"""

from __future__ import annotations

from typing import Any

from vat.control.files import (
    MAX_CONTENT_CHARS,
    WorkspaceError,
    validate_content,
    validate_dir_path,
    validate_relative_path,
)

MAX_TEXT_CHARS = 500
MAX_URL_CHARS = 500
MAX_KEY_COMBO = 4
MAX_STEPS = 15
MAX_WAIT_S = 5.0
MAX_SCROLL = 20
MAX_DRAG_S = 2.0
MIN_DRAG_S = 0.05

# Tên gọi thân thiện → tên chuẩn nội bộ. Khớp sau khi bỏ dấu/viết thường.
APP_ALIASES: dict[str, str] = {
    "notepad": "notepad",
    "so ghi": "notepad",
    "notepad++": "notepad",
    "calculator": "calculator",
    "calc": "calculator",
    "may tinh": "calculator",
    "explorer": "explorer",
    "file explorer": "explorer",
    "files": "explorer",
    "quan ly file": "explorer",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "edge",
    "microsoft edge": "edge",
    "msedge": "edge",
    "firefox": "firefox",
    "mozilla firefox": "firefox",
    "trinh duyet firefox": "firefox",
    "brave": "brave",
    "brave browser": "brave",
    "trinh duyet brave": "brave",
    "coccoc": "coccoc",
    "coc coc": "coccoc",
    "trinh duyet coccoc": "coccoc",
    "trinh duyet coc coc": "coccoc",
    "spotify": "spotify",
    "discord": "discord",
    "zalo": "zalo",
    "telegram": "telegram",
    "telegram desktop": "telegram",
    "word": "word",
    "microsoft word": "word",
    "winword": "word",
    "excel": "excel",
    "microsoft excel": "excel",
    "powerpoint": "powerpoint",
    "microsoft powerpoint": "powerpoint",
    "power pnt": "powerpoint",
    "powerpnt": "powerpoint",
    "outlook": "outlook",
    "microsoft outlook": "outlook",
    "vscode": "vscode",
    "vs code": "vscode",
    "visual studio code": "vscode",
    "code": "vscode",
    "vlc": "vlc",
    "vlc media player": "vlc",
    "paint": "paint",
    "mspaint": "paint",
    "settings": "settings",
    "cai dat": "settings",
}

# Tên chuẩn → các lệnh/đường dẫn sẽ thử mở (không bao giờ qua shell).
APP_COMMANDS: dict[str, tuple[str, ...]] = {
    "notepad": ("notepad.exe",),
    "calculator": ("calc.exe",),
    "explorer": ("explorer.exe",),
    "chrome": ("chrome.exe", "chrome"),
    "edge": ("msedge.exe", "msedge"),
    "firefox": ("firefox.exe", "firefox"),
    "brave": ("brave.exe", "brave"),
    "coccoc": ("coccoc.exe",),
    "spotify": ("spotify.exe", "spotify"),
    "discord": ("discord.exe", "discord"),
    "zalo": ("zalo.exe",),
    "telegram": ("telegram.exe",),
    "word": ("winword.exe",),
    "excel": ("excel.exe",),
    "powerpoint": ("powerpnt.exe",),
    "outlook": ("outlook.exe",),
    "vscode": ("code.exe", "code"),
    "vlc": ("vlc.exe",),
    "paint": ("mspaint.exe",),
    "settings": ("ms-settings:",),
}

FILE_ACTIONS = frozenset({"write_file", "append_file", "read_file", "list_files"})

MODIFIER_KEYS = {"ctrl", "alt", "shift", "win"}
_MODIFIER_ORDER = ("ctrl", "alt", "shift", "win")

# Tổ hợp nguy hiểm: mở Run / menu hệ thống / lưu / thoát / Task Manager…
BLOCKED_KEY_COMBOS: tuple[frozenset[str], ...] = (
    frozenset({"win", "r"}),
    frozenset({"win", "x"}),
    frozenset({"win", "s"}),
    frozenset({"win", "q"}),
    frozenset({"ctrl", "esc"}),
)

KEY_ALIASES: dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
    "win": "win",
    "windows": "win",
    "meta": "win",
    "enter": "enter",
    "return": "enter",
    "esc": "esc",
    "escape": "esc",
    "tab": "tab",
    "space": "space",
    "spacebar": "space",
    "backspace": "backspace",
    "delete": "delete",
    "del": "delete",
    "insert": "insert",
    "ins": "insert",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "pgup": "pageup",
    "pagedown": "pagedown",
    "pgdn": "pagedown",
    "up": "up",
    "arrowup": "up",
    "down": "down",
    "arrowdown": "down",
    "left": "left",
    "arrowleft": "left",
    "right": "right",
    "arrowright": "right",
    "capslock": "capslock",
    "printscreen": "printscreen",
    "prtsc": "printscreen",
    "minus": "minus",
    "equals": "equals",
    "comma": "comma",
    "period": "period",
    "slash": "slash",
    "backslash": "backslash",
    "semicolon": "semicolon",
    "apostrophe": "apostrophe",
    "bracketleft": "bracketleft",
    "bracketright": "bracketright",
    "grave": "grave",
}
for _letter in "abcdefghijklmnopqrstuvwxyz":
    KEY_ALIASES[_letter] = _letter
for _digit in "0123456789":
    KEY_ALIASES[_digit] = _digit
for _n in range(1, 25):
    KEY_ALIASES[f"f{_n}"] = f"f{_n}"


class PlanError(ValueError):
    """Kế hoạch do LLM đề xuất không hợp lệ hoặc không an toàn."""


def allowed_apps_text() -> str:
    """Comma-separated canonical allow-listed app names for prompts."""
    return ", ".join(sorted(set(APP_ALIASES.values())))


def _normalize_app_name(name: Any) -> str:
    from vat.util.text import tokens

    # Bỏ dấu, viết thường, bỏ ký tự lạ: "Máy Tính" / "may tinh" / "notepad.exe"
    # đều thành cùng một dạng để khớp APP_ALIASES.
    text = " ".join(tokens(str(name or "")))
    # "mở ứng dụng notepad" / "app notepad" — chỉ lấy phần tên cuối.
    for prefix in ("ung dung ", "app ", "chuong trinh "):
        if text.startswith(prefix):
            text = text[len(prefix) :].strip()
    if text.endswith(" exe"):
        text = text[:-4].strip()
    return text


def canonical_app(name: Any) -> str | None:
    """Return the canonical allow-listed app name, or None."""
    text = _normalize_app_name(name)
    if not text:
        return None
    if text in APP_ALIASES:
        return APP_ALIASES[text]
    return None


def _require_int(value: Any, name: str, *, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PlanError(f"'{name}' phải là số nguyên.")
    number = int(value)
    if number != value:
        raise PlanError(f"'{name}' phải là số nguyên.")
    if number < low or number > high:
        raise PlanError(f"'{name}' ngoài khoảng cho phép ({low}..{high}).")
    return number


def _require_str(value: Any, name: str, *, max_len: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise PlanError(f"'{name}' phải là chuỗi.")
    text = value if allow_empty else value.strip()
    if not text and not allow_empty:
        raise PlanError(f"Thiếu '{name}'.")
    if len(text) > max_len:
        raise PlanError(f"'{name}' quá dài (tối đa {max_len} ký tự).")
    if "\x00" in text:
        raise PlanError(f"'{name}' chứa ký tự không hợp lệ.")
    return text


def _validate_url(value: Any) -> str:
    url = _require_str(value, "url", max_len=MAX_URL_CHARS)
    if any(ch.isspace() for ch in url) or any(ord(ch) < 32 for ch in url):
        raise PlanError("URL chứa ký tự không hợp lệ.")
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise PlanError("Chỉ mở được URL http:// hoặc https://.")
    return url


def _validate_keys(value: Any) -> str:
    raw = _require_str(value, "keys", max_len=100)
    parts = [p.strip().lower() for p in raw.split("+")]
    if not parts or any(not p for p in parts):
        raise PlanError("Tổ hợp phím không hợp lệ (vd 'ctrl+s').")
    if len(parts) > MAX_KEY_COMBO:
        raise PlanError(f"Tổ hợp phím tối đa {MAX_KEY_COMBO} phím.")
    keys: list[str] = []
    for part in parts:
        canonical = KEY_ALIASES.get(part)
        if canonical is None:
            raise PlanError(f"Phím '{part}' không nằm trong danh sách cho phép.")
        keys.append(canonical)
    if len(set(keys)) != len(keys):
        raise PlanError("Tổ hợp phím bị trùng phím.")
    if all(k in MODIFIER_KEYS for k in keys):
        raise PlanError("Tổ hợp chỉ có phím bổ trợ — cần thêm phím chính.")
    # Chuẩn hoá thứ tự: phím bổ trợ trước (ctrl, alt, shift, win), rồi phím chính.
    mods = [m for m in _MODIFIER_ORDER if m in keys]
    others = [k for k in keys if k not in MODIFIER_KEYS]
    ordered = mods + others
    key_set = frozenset(ordered)
    if any(key_set == blocked for blocked in BLOCKED_KEY_COMBOS):
        raise PlanError("Tổ hợp phím này bị chặn vì lý do an toàn.")
    return "+".join(ordered)


def _validate_duration(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PlanError("'duration' phải là số.")
    seconds = float(value)
    if seconds != seconds:  # NaN
        raise PlanError("'duration' phải là số.")
    return round(max(MIN_DRAG_S, min(MAX_DRAG_S, seconds)), 2)


def validate_action(raw: Any, *, allow_files: bool = True) -> dict[str, Any]:
    """Validate one action and return a canonical copy (never trust the LLM)."""
    if not isinstance(raw, dict):
        raise PlanError("Mỗi thao tác phải là một object JSON.")
    kind = str(raw.get("type", "") or "").strip().lower()

    if kind == "open_app":
        app = canonical_app(raw.get("app"))
        if app is None:
            raise PlanError(
                "App không được hỗ trợ. Chỉ mở được: "
                + allowed_apps_text()
                + "."
            )
        return {"type": "open_app", "app": app}

    if kind == "open_url":
        return {"type": "open_url", "url": _validate_url(raw.get("url"))}

    if kind == "type_text":
        text = _require_str(raw.get("text"), "text", max_len=MAX_TEXT_CHARS)
        return {"type": "type_text", "text": text}

    if kind == "press_keys":
        return {"type": "press_keys", "keys": _validate_keys(raw.get("keys"))}

    if kind == "click":
        x = _require_int(raw.get("x"), "x", low=0, high=65535)
        y = _require_int(raw.get("y"), "y", low=0, high=65535)
        button = str(raw.get("button", "left") or "left").strip().lower()
        if button not in ("left", "right", "middle"):
            raise PlanError("Nút chuột chỉ được là left, right hoặc middle.")
        clicks = _require_int(raw.get("clicks", 1), "clicks", low=1, high=2)
        return {
            "type": "click",
            "x": x,
            "y": y,
            "button": button,
            "clicks": clicks,
        }

    if kind == "move":
        x = _require_int(raw.get("x"), "x", low=0, high=65535)
        y = _require_int(raw.get("y"), "y", low=0, high=65535)
        return {"type": "move", "x": x, "y": y}

    if kind == "drag":
        x1 = _require_int(raw.get("x1"), "x1", low=0, high=65535)
        y1 = _require_int(raw.get("y1"), "y1", low=0, high=65535)
        x2 = _require_int(raw.get("x2"), "x2", low=0, high=65535)
        y2 = _require_int(raw.get("y2"), "y2", low=0, high=65535)
        duration = _validate_duration(raw.get("duration", 0.3))
        return {
            "type": "drag",
            "x1": x1,
            "y1": y1,
            "x2": x2,
            "y2": y2,
            "duration": duration,
        }

    if kind == "scroll":
        amount = _require_int(raw.get("amount"), "amount", low=-MAX_SCROLL, high=MAX_SCROLL)
        if amount == 0:
            raise PlanError("Số nấc cuộn phải khác 0.")
        return {"type": "scroll", "amount": amount}

    if kind == "wait":
        value = raw.get("seconds", 0.5)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise PlanError("'seconds' phải là số.")
        seconds = max(0.05, min(MAX_WAIT_S, float(value)))
        return {"type": "wait", "seconds": round(seconds, 2)}

    if kind in FILE_ACTIONS:
        if not allow_files:
            raise PlanError("Thao tác đọc/ghi file đang tắt trong cấu hình.")
        if kind == "list_files":
            try:
                path = validate_dir_path(raw.get("path", ""))
            except WorkspaceError as exc:
                raise PlanError(str(exc)) from exc
            return {"type": "list_files", "path": path}
        try:
            path = validate_relative_path(raw.get("path"))
        except WorkspaceError as exc:
            raise PlanError(str(exc)) from exc
        if kind == "read_file":
            return {"type": "read_file", "path": path}
        try:
            content = validate_content(raw.get("content"))
        except WorkspaceError as exc:
            raise PlanError(str(exc)) from exc
        return {"type": kind, "path": path, "content": content}

    raise PlanError(f"Loại thao tác '{kind}' không được phép.")


def validate_actions(
    raw: Any, *, max_steps: int = 8, allow_files: bool = True
) -> list[dict[str, Any]]:
    """Validate a full plan; reject the whole plan when any step is unsafe."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise PlanError("'actions' phải là một mảng.")
    limit = max(1, min(int(max_steps), MAX_STEPS))
    if len(raw) > limit:
        raise PlanError(f"Tối đa {limit} thao tác mỗi lệnh.")
    return [validate_action(item, allow_files=allow_files) for item in raw]


def validate_step_count(actions: list[dict[str, Any]], config_limit: int) -> list[dict[str, Any]]:
    limit = max(1, min(int(config_limit), MAX_STEPS))
    if len(actions) > limit:
        raise PlanError(f"Tối đa {limit} thao tác mỗi lệnh.")
    return actions
