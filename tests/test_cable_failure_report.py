"""A dropped CABLE must show on the dashboard, not just stop the mic silently."""

import vat.__main__ as main_mod
from vat.config import load_config
from vat.pipeline.gate import Gate
from vat.pipeline.session import Session
from vat.ui.server import AppState


def _state(tmp_path):
    cfg = load_config(tmp_path / "c.toml")
    return AppState(config=cfg, session=Session(cfg.gate), gate=Gate(cfg.may))


class _Out:
    def __init__(self):
        self.failed = False
        self.error = ""


def test_cable_failure_is_reported_once(tmp_path):
    state = _state(tmp_path)
    out = _Out()
    out.failed = True
    out.error = "device lost"

    assert main_mod.report_cable_failure(state, out) is True
    assert "CABLE" in state.last_error or "mic" in state.last_error.lower()
    assert any(r["kind"] == "error" for r in state.transcript)

    before = len(state.transcript)
    assert main_mod.report_cable_failure(state, out) is False
    assert len(state.transcript) == before


def test_no_error_when_cable_healthy(tmp_path):
    state = _state(tmp_path)
    assert main_mod.report_cable_failure(state, _Out()) is False
    assert state.last_error == ""


def test_report_clears_when_cable_recovers(tmp_path):
    state = _state(tmp_path)
    out = _Out()
    out.failed = True
    out.error = "device lost"
    main_mod.report_cable_failure(state, out)

    out.failed = False
    main_mod.report_cable_failure(state, out)
    # A recovery should be visible too, so the user knows the mic is back.
    assert "CABLE" in state.last_error
    assert "lại" in state.last_error.lower() or "ok" in state.last_error.lower()
