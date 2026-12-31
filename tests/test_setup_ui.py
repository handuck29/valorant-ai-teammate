"""Dashboard v0.7.0: trang Thiết lập tự động + nhận token LAN qua #token=."""

from pathlib import Path

HTML = (Path(__file__).resolve().parents[1] / "src" / "vat" / "ui" / "static" / "index.html").read_text(
    encoding="utf-8"
)


def test_setup_panel_elements_exist():
    for element_id in (
        "setupSection",
        "setupNavCount",
        "setupSummary",
        "setupList",
        "setupJob",
        "setupBanner",
        "setupBannerTitle",
        "setupBannerText",
        "setupBannerBtn",
        "btnSetupRefresh",
        "btnSetupAll",
    ):
        assert f'id="{element_id}"' in HTML, element_id
    assert 'data-page="setup"' in HTML
    assert "Thiết lập tự động" in HTML


def test_setup_js_uses_status_and_install_routes():
    assert 'api("/api/setup/status")' in HTML
    assert 'api("/api/setup/install", { method: "POST"' in HTML
    assert 'installSetup("auto", true)' in HTML
    assert "data.auto_pending && data.first_run && !setupAutoTried" in HTML
    assert 'installSetup("all")' in HTML
    assert "function refreshSetup(" in HTML
    assert "function renderSetup(" in HTML
    assert "function renderSetupJob(" in HTML


def test_setup_status_never_auto_installs_from_get():
    # The only place that calls /api/setup/install is installSetup(), triggered
    # from JS after reading status. A plain GET must not mutate anything.
    assert HTML.count('api("/api/setup/install"') == 1


def test_token_hash_bootstrap_stores_and_strips_fragment():
    assert 'localStorage.setItem("vat_token", tok)' in HTML
    assert "history.replaceState(null, \"\", location.pathname + location.search)" in HTML
    assert 'new URLSearchParams(raw)' in HTML
    assert 'params.get("token")' in HTML


def test_existing_dashboard_contract_still_present():
    for needle in (
        'id="budgetUsd"',
        'id="priceIn"',
        'id="priceOut"',
        'id="monitorCable"',
        'id="controlToggle"',
        'id="memoryEnabled"',
        'setInterval(poll, 1000)',
        "refreshControlScreen()",
    ):
        assert needle in HTML, needle
    assert HTML.count('type="checkbox"') >= 1
