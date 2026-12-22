"""Overlay: điều khiển luồng, không cần màn hình thật để test."""

from vat.draw.commands import DrawAction, describe
from vat.draw.overlay import OverlayController, target_rows


class FakeWindow:
    def __init__(self):
        self.shown = []
        self.afters = []
        self.closed = False

    def show(self, lines):
        self.shown.append(list(lines))

    def after(self, ms, callback):
        self.afters.append((ms, callback))

    def close(self):
        self.closed = True

    def mainloop(self):
        pass


def _controller(enabled=True):
    return OverlayController(enabled=enabled)


def test_disabled_controller_ignores_draws():
    c = _controller(enabled=False)
    c.apply([DrawAction("text", text="a")])
    assert c._queue.empty()


def test_tick_draws_text_and_clear():
    c = _controller()
    w = FakeWindow()
    c._window = w
    c.apply([DrawAction("text", text="dịch: vào A")])
    c._tick()
    assert w.shown[-1][0].text == "dịch: vào A"
    c.clear()
    c._tick()
    assert w.shown[-1] == []


def test_tick_counts_down_timer_then_removes(monkeypatch):
    import vat.draw.overlay as overlay_mod

    now = [100.0]
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: now[0])
    c = _controller()
    w = FakeWindow()
    c._window = w
    c.apply([DrawAction("timer", seconds=5, label="Bom")])
    c._tick()
    assert w.shown[-1][0].text == "Bom 0:05"
    now[0] = 103.0
    c._tick()
    assert w.shown[-1][0].text == "Bom 0:02"
    now[0] = 106.0
    c._tick()
    assert w.shown[-1] == []


def test_stop_closes_window_on_next_tick():
    c = _controller()
    w = FakeWindow()
    c._window = w
    c._stop.set()
    c._tick()
    assert w.closed is True


def test_factory_failure_reports_instead_of_crashing():
    messages = []

    def boom(**kwargs):
        raise RuntimeError("no display")

    c = OverlayController(enabled=True, on_status=messages.append, renderer_factory=boom)
    c._run()
    assert c.failed is True
    assert c.enabled is False
    assert "no display" in messages[-1]


def test_apply_after_failure_is_safe():
    c = _controller()
    c._failed = True
    c.apply([DrawAction("text", text="a")])
    assert c._queue.empty()


def test_set_enabled_false_clears_status():
    messages = []
    c = OverlayController(enabled=True, on_status=messages.append)
    c.set_enabled(False)
    assert c.enabled is False
    assert messages[-1] == ""


def test_target_rows_limits_long_text():
    text = "\n".join(str(i) for i in range(40))
    out = target_rows(text)
    assert out.count("\n") == 24
    assert out.endswith("…")


def test_describe_actions():
    assert describe([DrawAction("timer", seconds=40, label="Bom")]) == "Bom 40s"
    assert describe([DrawAction("text", text="vào A"), DrawAction("clear")]) == "vào A · xoá"


class _FakeOrch:
    ai_name = "May"


class _FakeOverlay:
    def __init__(self):
        self.enabled = False
        self.failed = False
        self.calls = []

    def set_enabled(self, value):
        self.calls.append(bool(value))
        self.enabled = bool(value)


def test_live_config_toggles_overlay(tmp_path):
    from vat import __main__ as main_mod
    from vat.config import load_config
    from vat.pipeline.gate import Gate
    from vat.pipeline.session import Session
    from vat.ui.server import AppState

    cfg = load_config(tmp_path / "c.toml")
    state = AppState(config=cfg, session=Session(cfg.gate), gate=Gate(cfg.may))
    fake = _FakeOverlay()
    state.config.draw.enabled = True
    main_mod._apply_live_config(state, None, _FakeOrch(), overlay=fake)
    assert fake.enabled is True and fake.calls == [True]
    # Second loop: already on, no restart.
    main_mod._apply_live_config(state, None, _FakeOrch(), overlay=fake)
    assert fake.calls == [True]
    state.config.draw.enabled = False
    main_mod._apply_live_config(state, None, _FakeOrch(), overlay=fake)
    assert fake.enabled is False and fake.calls == [True, False]


def test_live_config_skips_failed_overlay(tmp_path):
    from vat import __main__ as main_mod
    from vat.config import load_config
    from vat.pipeline.gate import Gate
    from vat.pipeline.session import Session
    from vat.ui.server import AppState

    cfg = load_config(tmp_path / "c.toml")
    state = AppState(config=cfg, session=Session(cfg.gate), gate=Gate(cfg.may))
    fake = _FakeOverlay()
    fake.failed = True
    state.config.draw.enabled = True
    main_mod._apply_live_config(state, None, _FakeOrch(), overlay=fake)
    assert fake.calls == []


def test_check_overlay_cli_uses_overlay_and_exits_zero(monkeypatch):
    import types

    import vat.draw.overlay as overlay_mod
    from vat import __main__ as main_mod

    shown = []

    class FakeWindow:
        def __init__(self, **kwargs):
            self.root = types.SimpleNamespace(
                update=lambda: None, after=lambda ms, cb: None
            )

        def show(self, lines):
            shown.append(lines[0].text)

        def close(self):
            pass

        def mainloop(self):
            pass

    monkeypatch.setattr(overlay_mod, "TkOverlay", FakeWindow)
    assert main_mod.main(["--check-overlay"]) == 0
    assert shown == ["Bom 0:40"]


def test_check_overlay_cli_reports_failure(monkeypatch):
    import vat.draw.overlay as overlay_mod
    from vat import __main__ as main_mod

    def boom(**kwargs):
        raise RuntimeError("no display")

    monkeypatch.setattr(overlay_mod, "TkOverlay", boom)
    assert main_mod.main(["--check-overlay"]) == 2
