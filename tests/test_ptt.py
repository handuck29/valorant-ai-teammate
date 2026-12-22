"""Auto-PTT: logic thuần PttController + backend giả, không cần Windows."""

from __future__ import annotations

import pytest

from vat.audio.ptt import (
    PttController,
    hotkey_vk,
    process_name_matches_valorant,
)
from vat.config import PttConfig


class FakeBackend:
    def __init__(self, foreground=True):
        self.foreground = foreground
        self.events: list[tuple[str, str]] = []
        self.press_error: Exception | None = None
        self.release_error: Exception | None = None
        self.foreground_checks = 0

    def is_foreground(self) -> bool:
        self.foreground_checks += 1
        if isinstance(self.foreground, Exception):
            raise self.foreground
        return bool(self.foreground)

    def press(self, key: str) -> None:
        if self.press_error is not None:
            raise self.press_error
        self.events.append(("press", key))

    def release(self, key: str) -> None:
        if self.release_error is not None:
            raise self.release_error
        self.events.append(("release", key))


def _ctrl(backend=None, **cfg):
    backend = backend or FakeBackend()
    base = dict(enabled=True, key="V", max_hold_s=20.0, tail_ms=150)
    base.update(cfg)
    errors: list[str] = []
    ctrl = PttController(
        backend, lambda: PttConfig(**base), on_error=errors.append
    )
    return ctrl, backend, errors


def test_hotkey_vk_letters_digits_and_f_keys():
    assert hotkey_vk("V") == ord("V")
    assert hotkey_vk("v") == ord("V")
    assert hotkey_vk("0") == ord("0")
    assert hotkey_vk("F1") == 0x70
    assert hotkey_vk("f12") == 0x70 + 11
    assert hotkey_vk("F24") == 0x70 + 23
    for bad in ("", "VV", "F0", "F25", "space", "V ", "1V", None):
        if bad == "V ":
            assert hotkey_vk(bad) == ord("V")
        else:
            assert hotkey_vk(bad) is None


def test_process_name_matches_valorant():
    assert process_name_matches_valorant(r"C:\Riot Games\VALORANT\live\VALORANT-Win64-Shipping.exe")
    assert process_name_matches_valorant(r"C:\x\valorant.exe")
    assert not process_name_matches_valorant(r"C:\Riot Games\Riot Client\RiotClientServices.exe")
    assert not process_name_matches_valorant(r"C:\Windows\explorer.exe")
    assert not process_name_matches_valorant("")


def test_disabled_never_presses_or_checks_foreground():
    ctrl, backend, errors = _ctrl(enabled=False)
    ctrl.tick(speaking=True, now=0.0)
    ctrl.tick(speaking=True, now=1.0)
    assert backend.events == [] and backend.foreground_checks == 0
    assert ctrl.status == "tắt" and not ctrl.held and errors == []


def test_presses_once_while_speaking_and_releases_after_tail():
    ctrl, backend, _ = _ctrl(tail_ms=150)
    ctrl.tick(speaking=True, now=10.0)
    ctrl.tick(speaking=True, now=10.05)
    ctrl.tick(speaking=True, now=10.10)
    assert backend.events == [("press", "V")]
    assert ctrl.held and ctrl.key == "V" and "giữ V" in ctrl.status
    ctrl.tick(speaking=False, now=10.20)  # tail not elapsed yet
    assert ctrl.held and len(backend.events) == 1
    ctrl.tick(speaking=False, now=10.26)
    assert not ctrl.held
    assert backend.events == [("press", "V"), ("release", "V")]
    assert "nhả V" in ctrl.status


def test_tail_zero_releases_on_first_silent_tick():
    ctrl, backend, _ = _ctrl(tail_ms=0)
    ctrl.tick(speaking=True, now=1.0)
    ctrl.tick(speaking=False, now=1.02)
    assert backend.events == [("press", "V"), ("release", "V")]


def test_speaking_again_within_tail_keeps_key_held():
    ctrl, backend, _ = _ctrl(tail_ms=500)
    ctrl.tick(speaking=True, now=1.0)
    ctrl.tick(speaking=False, now=1.2)
    ctrl.tick(speaking=True, now=1.4)
    assert ctrl.held and backend.events == [("press", "V")]
    ctrl.tick(speaking=False, now=2.1)
    assert not ctrl.held


def test_not_foreground_never_presses():
    ctrl, backend, _ = _ctrl(backend=FakeBackend(foreground=False))
    ctrl.tick(speaking=True, now=1.0)
    ctrl.tick(speaking=True, now=1.1)
    assert backend.events == [] and not ctrl.held


def test_focus_loss_while_held_releases_immediately_and_represses_on_return():
    backend = FakeBackend(foreground=True)
    ctrl, backend, _ = _ctrl(backend=backend, tail_ms=500)
    ctrl.tick(speaking=True, now=1.0)
    assert ctrl.held
    backend.foreground = False
    ctrl.tick(speaking=True, now=1.05)
    assert not ctrl.held and backend.events == [("press", "V"), ("release", "V")]
    ctrl.tick(speaking=True, now=1.10)
    assert not ctrl.held and len(backend.events) == 2
    backend.foreground = True
    ctrl.tick(speaking=True, now=1.15)
    assert ctrl.held and backend.events[-1] == ("press", "V")


def test_max_hold_releases_blocks_until_silence_then_allows_again():
    ctrl, backend, errors = _ctrl(max_hold_s=5.0, tail_ms=150)
    ctrl.tick(speaking=True, now=0.0)
    ctrl.tick(speaking=True, now=2.0)
    assert ctrl.held
    ctrl.tick(speaking=True, now=5.0)  # exactly max_hold
    assert not ctrl.held
    assert backend.events == [("press", "V"), ("release", "V")]
    assert errors and "5" in errors[-1] and "PTT" in errors[-1]
    ctrl.tick(speaking=True, now=5.1)
    ctrl.tick(speaking=True, now=6.0)
    assert len(backend.events) == 2  # blocked for the rest of this utterance
    ctrl.tick(speaking=False, now=6.1)
    ctrl.tick(speaking=True, now=6.3)
    assert ctrl.held and len(backend.events) == 3


def test_disable_while_held_releases_immediately_and_resets_status():
    cfg = PttConfig(enabled=True, key="V", max_hold_s=20.0, tail_ms=500)
    backend = FakeBackend()
    ctrl = PttController(backend, lambda: cfg)
    ctrl.tick(speaking=True, now=1.0)
    assert ctrl.held
    cfg.enabled = False
    ctrl.tick(speaking=True, now=1.05)
    assert not ctrl.held and backend.events == [("press", "V"), ("release", "V")]
    assert ctrl.status == "tắt"


def test_key_change_while_held_releases_old_and_presses_new():
    cfg = PttConfig(enabled=True, key="V", max_hold_s=20.0, tail_ms=500)
    backend = FakeBackend()
    ctrl = PttController(backend, lambda: cfg)
    ctrl.tick(speaking=True, now=1.0)
    cfg.key = "b"
    ctrl.tick(speaking=True, now=1.05)
    assert ctrl.held and ctrl.key == "B"
    assert backend.events == [("press", "V"), ("release", "V"), ("press", "B")]


def test_press_error_reported_and_blocked_until_silence():
    backend = FakeBackend()
    backend.press_error = OSError("SendInput bị chặn")
    ctrl, backend, errors = _ctrl(backend=backend)
    ctrl.tick(speaking=True, now=1.0)
    ctrl.tick(speaking=True, now=1.1)
    assert not ctrl.held and backend.events == []
    assert len(errors) == 1 and "SendInput bị chặn" in errors[0]
    backend.press_error = None
    ctrl.tick(speaking=True, now=1.2)  # still blocked for this utterance
    assert not ctrl.held
    ctrl.tick(speaking=False, now=1.3)
    ctrl.tick(speaking=True, now=1.4)
    assert ctrl.held and backend.events == [("press", "V")]


def test_release_error_is_reported_once_and_does_not_retry():
    backend = FakeBackend()
    backend.release_error = OSError("mất kết nối")
    ctrl, backend, errors = _ctrl(backend=backend, tail_ms=0)
    ctrl.tick(speaking=True, now=1.0)
    ctrl.tick(speaking=False, now=1.1)
    assert not ctrl.held
    assert len(errors) == 1 and "nhả" in errors[0] and "mất kết nối" in errors[0]
    ctrl.tick(speaking=False, now=1.2)
    assert len(errors) == 1


def test_foreground_check_error_reported_and_blocked_for_utterance():
    backend = FakeBackend(foreground=RuntimeError("GetForegroundWindow lỗi"))
    ctrl, backend, errors = _ctrl(backend=backend)
    ctrl.tick(speaking=True, now=1.0)
    ctrl.tick(speaking=True, now=1.1)
    assert not ctrl.held and backend.events == []
    assert len(errors) == 1 and "cửa sổ" in errors[0] and "GetForegroundWindow" in errors[0]
    backend.foreground = True
    ctrl.tick(speaking=True, now=1.2)  # blocked
    assert not ctrl.held
    ctrl.tick(speaking=False, now=1.3)
    ctrl.tick(speaking=True, now=1.4)
    assert ctrl.held


def test_cancel_releases_without_tail_and_new_utterance_still_presses():
    ctrl, backend, _ = _ctrl(tail_ms=800)
    ctrl.tick(speaking=True, now=1.0)
    ctrl.cancel()
    assert not ctrl.held and backend.events == [("press", "V"), ("release", "V")]
    ctrl.tick(speaking=False, now=1.05)
    ctrl.tick(speaking=True, now=1.1)
    assert ctrl.held and backend.events[-1] == ("press", "V")


def test_shutdown_release_blocks_repress_even_if_still_speaking():
    ctrl, backend, _ = _ctrl(tail_ms=100)
    ctrl.tick(speaking=True, now=1.0)
    ctrl.release()
    assert not ctrl.held and backend.events == [("press", "V"), ("release", "V")]
    ctrl.tick(speaking=True, now=1.1)
    assert not ctrl.held and len(backend.events) == 2


def test_release_when_never_pressed_is_noop():
    ctrl, backend, errors = _ctrl()
    ctrl.release()
    ctrl.cancel()
    ctrl.tick(speaking=False, now=1.0)
    assert backend.events == [] and errors == []


def test_invalid_numeric_config_uses_safe_defaults():
    class Weird:
        enabled = True
        key = "V"
        max_hold_s = "không phải số"
        tail_ms = "x"

    backend = FakeBackend()
    ctrl = PttController(backend, lambda: Weird())
    ctrl.tick(speaking=True, now=0.0)
    assert ctrl.held and backend.events == [("press", "V")]


def test_press_before_speaking_only_when_foreground():
    ctrl, backend, _ = _ctrl()
    ctrl.tick(speaking=False, now=0.0)
    assert backend.events == [] and backend.foreground_checks == 0
