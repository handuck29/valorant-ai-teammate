from starlette.testclient import TestClient

from vat.config import GateConfig, MayConfig, load_config
from vat.pipeline.gate import Gate
from vat.pipeline.session import CostMeter, Session
from vat.ui.server import AppState, create_app


def _client(tmp_path):
    cfg = load_config(tmp_path / "c.toml")
    cfg.ui.token = "tok"
    st = AppState(
        config=cfg,
        session=Session(GateConfig()),
        gate=Gate(MayConfig()),
        cost=CostMeter(),
        config_path=tmp_path / "c.toml",
    )
    return TestClient(create_app(st)), st


def test_context_defaults(tmp_path):
    c, _ = _client(tmp_path)
    body = c.get("/api/context").json()
    assert body == {"map_name": "", "side": "", "score": "", "round_no": 0}


def test_context_saved(tmp_path):
    c, st = _client(tmp_path)
    r = c.post(
        "/api/context",
        json={"map_name": "Ascent", "side": "tấn công", "score": "3-2", "round_no": 6},
    )
    assert r.status_code == 200
    assert r.json()["map_name"] == "Ascent"
    assert st.match["round_no"] == 6
    assert c.get("/api/context").json()["score"] == "3-2"


def test_context_partial_update_keeps_other_fields(tmp_path):
    c, _ = _client(tmp_path)
    c.post("/api/context", json={"map_name": "Bind", "score": "1-0"})
    c.post("/api/context", json={"score": "2-0"})
    body = c.get("/api/context").json()
    assert body["map_name"] == "Bind"
    assert body["score"] == "2-0"


def test_context_rejects_bad_round(tmp_path):
    c, _ = _client(tmp_path)
    r = c.post("/api/context", json={"round_no": "không phải số"})
    assert r.status_code == 200
    assert r.json()["round_no"] == 0


def test_round_increments_context_round(tmp_path):
    c, _ = _client(tmp_path)
    c.post("/api/context", json={"round_no": 3})
    c.post("/api/round")
    assert c.get("/api/context").json()["round_no"] == 4


def test_match_resets_context(tmp_path):
    c, _ = _client(tmp_path)
    c.post("/api/context", json={"map_name": "Haven", "round_no": 9, "score": "7-2"})
    c.post("/api/match")
    body = c.get("/api/context").json()
    assert body["round_no"] == 1
    assert body["map_name"] == "Haven"


def test_context_requires_token_on_lan(tmp_path):
    cfg = load_config(tmp_path / "c.toml")
    cfg.ui.allow_lan = True
    cfg.ui.token = "tok"
    st = AppState(
        config=cfg,
        session=Session(GateConfig()),
        gate=Gate(MayConfig()),
        cost=CostMeter(),
        config_path=tmp_path / "c.toml",
    )
    c = TestClient(create_app(st))
    assert c.post("/api/context", json={"map_name": "A"}).status_code == 401
    assert (
        c.post(
            "/api/context", json={"map_name": "A"}, headers={"X-VAT-Token": "tok"}
        ).status_code
        == 200
    )
