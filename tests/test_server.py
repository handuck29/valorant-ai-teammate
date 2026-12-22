from pathlib import Path

from starlette.testclient import TestClient
from vat.config import GateConfig, MayConfig, load_config
from vat.pipeline.gate import Gate
from vat.pipeline.session import CostMeter, Session
from vat.ui.server import AppState, create_app


def _client(tmp_path, allow_lan=False):
    cfg = load_config(tmp_path / "c.toml")
    cfg.ui.allow_lan = allow_lan
    cfg.ui.token = "tok"
    st = AppState(
        config=cfg,
        session=Session(GateConfig()),
        gate=Gate(MayConfig()),
        transcript=[],
        cost=CostMeter(),
        config_path=tmp_path / "c.toml",
    )
    return TestClient(create_app(st))


def test_index_served(tmp_path):
    body = _client(tmp_path).get("/").text
    assert "May" in body


def test_config_roundtrip(tmp_path):
    c = _client(tmp_path)
    cfg = c.get("/api/config").json()
    cfg["may"]["nickname"] = "Bin"
    r = c.post("/api/config", json=cfg)
    assert r.status_code == 200
    assert c.get("/api/config").json()["may"]["nickname"] == "Bin"
    assert (tmp_path / "c.toml").exists()


def test_mute_toggles(tmp_path):
    c = _client(tmp_path)
    assert c.post("/api/mute", json={"muted": True}).json()["muted"] is True
    assert c.post("/api/mute", json={"muted": False}).json()["muted"] is False


def test_lan_requires_token(tmp_path):
    c = _client(tmp_path, allow_lan=True)
    assert c.post("/api/config", json={}).status_code == 401
    assert c.post("/api/config", json={}, headers={"X-VAT-Token": "tok"}).status_code == 200


def test_lan_allows_read_without_token(tmp_path):
    c = _client(tmp_path, allow_lan=True)
    assert c.get("/api/transcript").status_code == 200


def test_localhost_needs_no_token(tmp_path):
    c = _client(tmp_path, allow_lan=False)
    assert c.post("/api/mute", json={"muted": True}).status_code == 200


def test_status_reports_last_error(tmp_path):
    cfg = load_config(tmp_path / "c.toml")
    st = AppState(config=cfg, session=Session(GateConfig()), gate=Gate(MayConfig()))
    st.note_error("Thiếu edge-tts: pip install edge-tts")
    c = TestClient(create_app(st))
    body = c.get("/api/status").json()
    assert body["last_error"] == "Thiếu edge-tts: pip install edge-tts"
    assert any(r["kind"] == "error" for r in st.transcript)


def test_status_clears_error_when_empty(tmp_path):
    cfg = load_config(tmp_path / "c.toml")
    st = AppState(config=cfg, session=Session(GateConfig()), gate=Gate(MayConfig()))
    c = TestClient(create_app(st))
    assert c.get("/api/status").json()["last_error"] == ""


def test_note_error_keeps_transcript_bounded(tmp_path):
    cfg = load_config(tmp_path / "c.toml")
    st = AppState(config=cfg, session=Session(GateConfig()), gate=Gate(MayConfig()))
    for i in range(250):
        st.note_error(f"lỗi {i}")
    assert len(st.transcript) <= 200
    assert st.last_error == "lỗi 249"


def test_api_key_never_returned(tmp_path):
    c = _client(tmp_path)
    c.post("/api/config", json={"api": {"api_key": "sk-secret"}})
    body = c.get("/api/config").text
    assert "sk-secret" not in body


def test_blank_api_key_keeps_old_one(tmp_path):
    c = _client(tmp_path)
    c.post("/api/config", json={"api": {"api_key": "sk-secret"}})
    cfg = c.get("/api/config").json()
    assert cfg["api"]["api_key_set"] is True
    cfg["api"]["api_key"] = ""
    cfg["may"]["nickname"] = "Khoa"
    c.post("/api/config", json=cfg)
    assert c.get("/api/config").json()["api"]["api_key_set"] is True


def test_say_queues_topic(tmp_path):
    c = _client(tmp_path)
    assert c.post("/api/say", json={"topic": "chào đội"}).json()["queued"] is True
    assert c.post("/api/say", json={"topic": ""}).status_code == 400


def test_bypass_sets_state(tmp_path):
    c = _client(tmp_path)
    assert c.post("/api/bypass", json={"bypass": True}).json()["bypass"] is True


def test_match_sets_intro_and_round_resets(tmp_path):
    c = _client(tmp_path)
    assert c.post("/api/match").json()["intro_pending"] is True
    assert c.post("/api/round").status_code == 200


def test_status_shape(tmp_path):
    body = _client(tmp_path).get("/api/status").json()
    for key in ("muted", "bypass", "cost_usd", "budget_usd", "engine"):
        assert key in body


def test_update_applies_gate_context(tmp_path):
    c = _client(tmp_path)
    c.post("/api/config", json={"may": {"agent": "Jett", "nickname": "Bin"}})
    # Server state gate was updated by the config route.
    st = c.app.state.vat
    assert st.gate.check("jett ơi").reason == "agent"


def test_check_reports_provider_status(tmp_path):
    from vat.providers.base import ProviderStatus

    cfg = load_config(tmp_path / "c.toml")
    st = AppState(
        config=cfg,
        session=Session(GateConfig()),
        gate=Gate(MayConfig()),
        provider_factory=lambda c: ProviderStatus(True, True, False, ["m1"], "1 model"),
    )
    c = TestClient(create_app(st))
    body = c.post("/api/check", json={}).json()
    assert body["ok"] is True
    assert "stt=có" in body["detail"].replace("stt=", "stt=")
    assert body["models"] == ["m1"]


def test_check_without_provider_factory(tmp_path):
    c = _client(tmp_path)
    body = c.post("/api/check", json={}).json()
    assert body["ok"] is False


def test_budget_usd_roundtrips_via_config_api(tmp_path):
    c = _client(tmp_path)
    r = c.post("/api/config", json={"api": {"budget_usd": 2.5}})
    assert r.status_code == 200
    assert r.json()["api"]["budget_usd"] == 2.5
    assert c.get("/api/config").json()["api"]["budget_usd"] == 2.5


def test_dashboard_exposes_budget_usd_field(tmp_path):
    """The budget error says 'tăng budget_usd' — the page must have that input wired."""
    html = _client(tmp_path).get("/").text
    assert 'id="budgetUsd"' in html
    assert "budget_usd" in html
    # fill() and collect() both reference the input.
    assert html.count('$("budgetUsd")') >= 2


def test_dashboard_exposes_price_fields(tmp_path):
    """Cost only accumulates when prices are set; dashboard must offer them."""
    html = _client(tmp_path).get("/").text
    assert 'id="priceIn"' in html and 'id="priceOut"' in html
    assert html.count('$("priceIn")') >= 2
    assert html.count('$("priceOut")') >= 2


def test_price_fields_roundtrip(tmp_path):
    c = _client(tmp_path)
    r = c.post("/api/config", json={"api": {"price_in_per_1m": 0.15, "price_out_per_1m": 0.6}})
    assert r.status_code == 200
    data = c.get("/api/config").json()["api"]
    assert data["price_in_per_1m"] == 0.15 and data["price_out_per_1m"] == 0.6


def test_draw_and_output_mode_config_roundtrip(tmp_path):
    import asyncio
    from starlette.testclient import TestClient
    from vat.config import load_config
    from vat.pipeline.gate import Gate
    from vat.pipeline.session import Session
    from vat.ui.server import AppState, create_app

    cfg = load_config(tmp_path / "c.toml")
    st = AppState(
        config=cfg, session=Session(cfg.gate), gate=Gate(cfg.may),
        config_path=tmp_path / "c.toml",
    )
    with TestClient(create_app(st)) as c:
        r = c.post("/api/config", json={"draw": {"enabled": True, "font_size": 32}, "audio": {"output_mode": "speakers"}})
        assert r.status_code == 200
        pub = c.get("/api/config").json()
        assert pub["draw"]["enabled"] is True and pub["draw"]["font_size"] == 32
        assert pub["audio"]["output_mode"] == "speakers"
        s = c.get("/api/status").json()
        assert s["draw_enabled"] is True and "overlay" in s
        assert c.post("/api/draw/clear", json={}).json()["ok"] is True
    assert st.draw_clear_pending is True


def test_v030_config_roundtrip(tmp_path):
    c = _client(tmp_path)
    pub = c.get("/api/config").json()
    assert pub["audio"]["monitor_cable"] is True
    assert pub["ptt"] == {
        "enabled": False,
        "key": "V",
        "max_hold_s": 20.0,
        "tail_ms": 150,
    }
    assert pub["vision"] == {
        "enabled": False,
        "model": "",
        "detail": "auto",
        "max_width": 1280,
        "jpeg_quality": 80,
        "cooldown_s": 5.0,
        "max_per_match": 20,
    }
    r = c.post(
        "/api/config",
        json={
            "audio": {"monitor_cable": False},
            "ptt": {"enabled": True, "key": "b", "max_hold_s": 12, "tail_ms": 200},
            "vision": {
                "enabled": True,
                "model": "vision-x",
                "detail": "LOW",
                "max_width": 1600,
                "jpeg_quality": 70,
                "cooldown_s": 3.5,
                "max_per_match": 8,
            },
        },
    )
    assert r.status_code == 200
    again = c.get("/api/config").json()
    assert again["audio"]["monitor_cable"] is False
    assert again["ptt"]["enabled"] is True and again["ptt"]["key"] == "B"
    assert again["ptt"]["max_hold_s"] == 12.0 and again["ptt"]["tail_ms"] == 200
    assert again["vision"]["enabled"] is True and again["vision"]["model"] == "vision-x"
    assert again["vision"]["detail"] == "low"
    assert again["vision"]["max_width"] == 1600
    assert again["vision"]["jpeg_quality"] == 70
    assert again["vision"]["cooldown_s"] == 3.5 and again["vision"]["max_per_match"] == 8
    # Persisted on disk too.
    from vat.config import load_config

    disk = load_config(tmp_path / "c.toml")
    assert disk.vision.enabled is True and disk.ptt.key == "B"
    assert disk.audio.monitor_cable is False


def test_v030_config_update_clamps_bad_values_and_keeps_api_key(tmp_path):
    c = _client(tmp_path)
    assert c.post("/api/config", json={"api": {"api_key": "sk-secret"}}).status_code == 200
    r = c.post(
        "/api/config",
        json={
            "ptt": {"key": "không hợp lệ", "max_hold_s": 999, "tail_ms": -10},
            "vision": {
                "detail": "ultra",
                "max_width": 1,
                "jpeg_quality": 999,
                "cooldown_s": -5,
                "max_per_match": 100000,
            },
            "api": {"api_key": ""},
        },
    )
    assert r.status_code == 200
    pub = c.get("/api/config").json()
    assert pub["ptt"]["key"] == "V"
    assert pub["ptt"]["max_hold_s"] == 60.0 and pub["ptt"]["tail_ms"] == 0
    assert pub["vision"]["detail"] == "auto"
    assert pub["vision"]["max_width"] == 320
    assert pub["vision"]["jpeg_quality"] == 95
    assert pub["vision"]["cooldown_s"] == 0.0
    assert pub["vision"]["max_per_match"] == 500
    assert pub["api"]["api_key_set"] is True and pub["api"]["api_key"] == ""
    assert "sk-secret" not in c.get("/api/config").text


def test_status_exposes_v030_fields(tmp_path):
    c = _client(tmp_path)
    body = c.get("/api/status").json()
    assert body["vision_enabled"] is False and body["vision_model"] == ""
    assert body["ptt_enabled"] is False and body["ptt_key"] == "V"
    assert body["monitor_cable"] is True
    c.post("/api/config", json={"ptt": {"enabled": True}, "vision": {"enabled": True, "model": "v"}})
    body = c.get("/api/status").json()
    assert body["ptt_enabled"] is True and body["vision_enabled"] is True
    assert body["vision_model"] == "v"


def test_dashboard_v030_controls_are_wired(tmp_path):
    html = _client(tmp_path).get("/").text
    for control in (
        "monitorCable",
        "visionBadge",
        "visionEnabled",
        "visionModel",
        "visionDetail",
        "visionMaxWidth",
        "visionQuality",
        "visionCooldown",
        "visionMaxPerMatch",
        "pttBadge",
        "pttEnabled",
        "pttKey",
        "pttMaxHold",
        "pttTail",
    ):
        assert f'id="{control}"' in html, control
    # fill() and collect() both reference each input. Numeric inputs are read
    # through num(id, fallback) in collect() so an empty field is never sent as 0.
    numeric = {
        "visionMaxWidth",
        "visionQuality",
        "visionCooldown",
        "visionMaxPerMatch",
        "pttMaxHold",
        "pttTail",
    }
    for field in (
        "monitorCable",
        "visionEnabled",
        "visionModel",
        "visionDetail",
        "visionMaxWidth",
        "visionQuality",
        "visionCooldown",
        "visionMaxPerMatch",
        "pttEnabled",
        "pttKey",
        "pttMaxHold",
        "pttTail",
    ):
        count = html.count(f'$("{field}")') + (
            html.count(f'num("{field}"') if field in numeric else 0
        )
        assert count >= 2, field
    # Clearing a numeric field must fall back to the backend default, not 0
    # (cooldown 0 / max_per_match 0 would mean unlimited vision).
    for call in (
        'num("visionMaxWidth", 1280)',
        'num("visionQuality", 80)',
        'num("visionCooldown", 5)',
        'num("visionMaxPerMatch", 20)',
        'num("pttMaxHold", 20)',
        'num("pttTail", 150)',
    ):
        assert call in html, call
    for badge in ("pttBadge", "visionBadge", "audioBadge"):
        assert f'const {badge} = $("{badge}")' in html
        assert f"{badge}.textContent" in html and f"{badge}.className" in html


def test_dashboard_v030_warnings_are_present(tmp_path):
    html = _client(tmp_path).get("/").text
    assert "Windowed Fullscreen" in html
    assert "tự chịu rủi ro tài khoản" in html
    assert "PTT-only" in html and "Voice Activity" in html
    assert "được gửi lên nhà cung cấp API" in html
    assert "không lưu file" in html
    assert "nói với đội" in html.lower()


def test_dashboard_mentions_english_relay_command(tmp_path):
    html = _client(tmp_path).get("/").text
    assert "tiếng Anh" in html
    assert "nhắn" in html.lower() or "nói với đội" in html.lower()
