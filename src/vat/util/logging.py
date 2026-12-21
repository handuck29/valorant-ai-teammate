"""Log JSONL, che các giá trị nhạy cảm trước khi ghi."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

_SENSITIVE_EXACT = {"api_key", "apikey", "token", "authorization", "secret", "password"}
_SENSITIVE_SUFFIXES = ("_key", "-key", "_token", "-token", "_secret", "-secret")
_log_path: Path | None = None


def _is_sensitive_key(key: str) -> bool:
    low = str(key).lower()
    if low in _SENSITIVE_EXACT:
        return True
    # api_key, X-VAT-Token, client_secret … but not prompt_tokens.
    return low.endswith(_SENSITIVE_SUFFIXES)


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if _is_sensitive_key(k):
                out[k] = "***"
            else:
                out[k] = _redact(v)
        return out
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def setup(level: str = "INFO", path: Path | None = None) -> None:
    """Configure console logging and a JSONL turn log."""
    global _log_path
    root = logging.getLogger()
    root.setLevel(level.upper())
    if not any(isinstance(h, logging.StreamHandler) for h in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)

    if path is not None:
        _log_path = Path(path)
        _log_path.parent.mkdir(parents=True, exist_ok=True)


def log_turn(record: dict) -> None:
    """Append one redacted JSON line to the turn log, if a path was configured."""
    safe = _redact(dict(record))
    safe.setdefault("ts", time.strftime("%H:%M:%S"))
    if _log_path is None:
        return
    with _log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(safe, ensure_ascii=False) + "\n")
