"""Quét model từ API, chọn model và kiểm tra model hoạt động thật."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from vat.config import GateConfig, MayConfig, load_config
from vat.pipeline.gate import Gate
from vat.pipeline.session import Session
from vat.providers.base import ModelCheckResult, ProviderError
from vat.providers.openai_compat import OpenAICompatProvider
from vat.ui.server import AppState, create_app


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _provider(handler, **opts):
    defaults = dict(chat_model="chat-m", stt_model="stt-m", tts_model="tts-m")
    defaults.update(opts)
    return OpenAICompatProvider(
        "https://api.example/v1",
        "sk-test",
        client=_client(handler),
        **defaults,
    )


# ---------------------------------------------------------------------------
# Provider: /models
# ---------------------------------------------------------------------------
def test_list_models_parses_sorts_and_dedupes():
    seen = {}

    def handler(req):
        seen["path"] = req.url.path
        seen["auth"] = req.headers.get("authorization")
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "zeta-model"},
                    {"id": "alpha-model"},
                    {"id": "alpha-model"},
                    {"name": "beta-model"},
                    "gamma-model",
                    {"id": ""},
                ]
            },
        )

    p = _provider(handler)
    assert p.list_models() == ["alpha-model", "beta-model", "gamma-model", "zeta-model"]
    assert seen["path"] == "/v1/models"
    assert seen["auth"] == "Bearer sk-test"


def test_list_models_accepts_top_level_list_and_models_key():
    p = _provider(lambda req: httpx.Response(200, json=["m2", {"id": "m1"}]))
    assert p.list_models() == ["m1", "m2"]
    p = _provider(lambda req: httpx.Response(200, json={"models": [{"name": "m3"}]}))
    assert p.list_models() == ["m3"]


def test_list_models_requires_key_and_base_url():
    p = OpenAICompatProvider(
        "https://api.example/v1",
        "",
        chat_model="c",
        stt_model="s",
        tts_model="t",
        client=_client(lambda req: httpx.Response(200, json={"data": []})),
    )
    with pytest.raises(ProviderError) as e:
        p.list_models()
    assert "API key" in str(e.value)

    p = OpenAICompatProvider(
        "",
        "sk-test",
        chat_model="c",
        stt_model="s",
        tts_model="t",
        client=_client(lambda req: httpx.Response(200, json={"data": []})),
    )
    with pytest.raises(ProviderError) as e:
        p.list_models()
    assert "Base URL" in str(e.value)


def test_list_models_404_suggests_manual_entry():
    p = _provider(lambda req: httpx.Response(404, json={"error": "not found"}))
    with pytest.raises(ProviderError) as e:
        p.list_models()
    msg = str(e.value)
    assert "/models" in msg and "thủ công" in msg


def test_list_models_surfaces_auth_error():
    p = _provider(
        lambda req: httpx.Response(
            401, json={"error": {"message": "invalid api key"}}
        )
    )
    with pytest.raises(ProviderError) as e:
        p.list_models()
    msg = str(e.value)
    assert "401" in msg and "invalid api key" in msg


# ---------------------------------------------------------------------------
# Provider: kiểm tra từng loại model
# ---------------------------------------------------------------------------
def test_check_chat_model_calls_chat_completions():
    seen = {}

    def handler(req):
        seen["path"] = req.url.path
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "OK"}}]}
        )

    result = _provider(handler).check_model("chat-m", kind="chat")
    assert result.ok is True
    assert "chat-m" in result.detail and "chat" in result.detail
    assert seen["path"] == "/v1/chat/completions"
    assert seen["body"]["model"] == "chat-m"
    assert seen["body"]["max_tokens"] <= 8


def test_check_vision_model_attaches_tiny_jpeg():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "trắng"}}]}
        )

    result = _provider(handler).check_model("vision-m", kind="vision")
    assert result.ok is True and "vision-m" in result.detail
    content = seen["body"]["messages"][0]["content"]
    assert isinstance(content, list)
    images = [p for p in content if p.get("type") == "image_url"]
    assert images and images[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert images[0]["image_url"]["detail"] == "low"


def test_check_stt_model_posts_multipart_wav():
    seen = {}

    def handler(req):
        seen["path"] = req.url.path
        seen["ctype"] = req.headers.get("content-type", "")
        seen["body"] = req.content
        return httpx.Response(200, json={"text": ""})

    result = _provider(handler).check_model("stt-m", kind="stt")
    assert result.ok is True and "stt-m" in result.detail
    assert seen["path"] == "/v1/audio/transcriptions"
    assert "multipart/form-data" in seen["ctype"]
    assert b'name="model"' in seen["body"] and b"stt-m" in seen["body"]
    assert b"RIFF" in seen["body"]


def test_check_tts_model_streams_pcm_and_sends_voice():
    seen = {}

    def handler(req):
        seen["path"] = req.url.path
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200, content=b"\x01\x02\x03\x04", headers={"content-type": "audio/pcm"}
        )

    result = _provider(handler).check_model(
        "tts-m", kind="tts", voice="alloy"
    )
    assert result.ok is True and "tts-m" in result.detail and "alloy" in result.detail
    assert seen["path"] == "/v1/audio/speech"
    assert seen["body"]["model"] == "tts-m"
    assert seen["body"]["voice"] == "alloy"
    assert seen["body"]["response_format"] == "pcm"


def test_check_tts_model_rejects_empty_or_json_response():
    empty = _provider(
        lambda req: httpx.Response(200, content=b"", headers={"content-type": "audio/pcm"})
    ).check_model("tts-m", kind="tts")
    assert empty.ok is False and "không có dữ liệu âm thanh" in empty.detail

    jsonish = _provider(
        lambda req: httpx.Response(
            200, json={"error": "nope"}, headers={"content-type": "application/json"}
        )
    ).check_model("tts-m", kind="tts")
    assert jsonish.ok is False and "JSON" in jsonish.detail


def test_check_model_failure_details_are_actionable():
    p = _provider(
        lambda req: httpx.Response(
            404, json={"error": {"message": "The model `bad` does not exist"}}
        )
    )
    chat = p.check_model("bad", kind="chat")
    assert chat.ok is False
    assert "404" in chat.detail and "does not exist" in chat.detail
    assert "chat" in chat.detail

    stt = p.check_model("bad", kind="stt")
    assert stt.ok is False
    assert "404" in stt.detail and "/audio/transcriptions" in stt.detail

    tts = p.check_model("bad", kind="tts")
    assert tts.ok is False
    assert "404" in tts.detail and "/audio/speech" in tts.detail


def test_check_model_handles_bad_response_shape_and_network():
    malformed = _provider(
        lambda req: httpx.Response(200, json={"unexpected": True})
    ).check_model("m", kind="chat")
    assert malformed.ok is False and "chat completions" in malformed.detail

    def offline(req):
        raise httpx.ConnectError("mất mạng")

    net = _provider(offline).check_model("m", kind="chat")
    assert net.ok is False and "mất mạng" in net.detail


def test_check_model_validation_and_missing_key():
    p = _provider(
        lambda req: httpx.Response(
            200, json={"choices": [{"message": {"content": "OK"}}]}
        )
    )
    assert p.check_model("", kind="chat").ok is False
    assert "Loại model không hợp lệ" in p.check_model("m", kind="visionx").detail

    no_key = OpenAICompatProvider(
        "https://api.example/v1",
        "",
        chat_model="c",
        stt_model="s",
        tts_model="t",
        client=_client(lambda req: httpx.Response(200, json={})),
    )
    r = no_key.check_model("m", kind="chat")
    assert r.ok is False and "API key" in r.detail

    no_url = OpenAICompatProvider(
        "",
        "sk-test",
        chat_model="c",
        stt_model="s",
        tts_model="t",
        client=_client(lambda req: httpx.Response(200, json={})),
    )
    r = no_url.check_model("m", kind="chat")
    assert r.ok is False and "Base URL" in r.detail


def test_errors_redact_api_key():
    def handler(req):
        return httpx.Response(
            401,
            json={"error": {"message": "Incorrect API key provided: sk-test"}},
        )

    p = _provider(handler)
    with pytest.raises(ProviderError) as e:
        p.list_models()
    assert "sk-test" not in str(e.value) and "***" in str(e.value)

    result = p.check_model("chat-m", kind="chat")
    assert result.ok is False
    assert "sk-test" not in result.detail and "***" in result.detail


# ---------------------------------------------------------------------------
# Dashboard API endpoints
# ---------------------------------------------------------------------------
class _FakeProvider:
    def __init__(self, cfg, *, models=None, result=None, error=None):
        self.cfg = cfg
        self.models = models if models is not None else ["m1", "m2"]
        self.result = result or ModelCheckResult(True, "Model chat 'm1' phản hồi OK.", 120)
        self.error = error
        self.calls = []

    def list_models(self):
        self.calls.append("list")
        if self.error:
            raise self.error
        return self.models

    def check_model(self, model, *, kind="chat", voice=""):
        self.calls.append(("check", model, kind, voice))
        if self.error:
            raise self.error
        return self.result


def _state(tmp_path, provider=None, cfg_mutator=None):
    cfg = load_config(tmp_path / "c.toml")
    cfg.api.base_url = "https://old.example/v1"
    cfg.api.api_key = "sk-old"
    if cfg_mutator:
        cfg_mutator(cfg)
    st = AppState(
        config=cfg,
        session=Session(GateConfig()),
        gate=Gate(MayConfig()),
        config_path=tmp_path / "c.toml",
    )
    if provider is None:
        fake = _FakeProvider(cfg)
        st.provider_builder = lambda c: _FakeProvider(
            c, models=fake.models, result=fake.result, error=fake.error
        )
        return st, fake
    if isinstance(provider, type):
        st.provider_builder = provider
    else:
        st.provider_builder = lambda c: provider
    return st, provider


def test_models_endpoint_uses_unsaved_form_values_and_dedupes(tmp_path):
    captured = {}

    class P:
        def __init__(self, cfg):
            captured["base_url"] = cfg.api.base_url
            captured["api_key"] = cfg.api.api_key

        def list_models(self):
            return [" m2 ", "m1", "m2", ""]

    st, _ = _state(tmp_path, provider=P)
    c = TestClient(create_app(st))
    r = c.post(
        "/api/models",
        json={"base_url": "https://new.example/v1", "api_key": "sk-new"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["models"] == ["m2", "m1"]
    assert body["count"] == 2
    assert captured == {
        "base_url": "https://new.example/v1",
        "api_key": "sk-new",
    }
    # Không âm thầm lưu cấu hình khi chỉ quét.
    assert st.config.api.base_url == "https://old.example/v1"
    assert st.config.api.api_key == "sk-old"


def test_models_endpoint_keeps_saved_key_when_form_key_blank(tmp_path):
    captured = {}

    class P:
        def __init__(self, cfg):
            captured["base_url"] = cfg.api.base_url
            captured["api_key"] = cfg.api.api_key

        def list_models(self):
            return ["m1"]

    st, _ = _state(tmp_path, provider=P)
    c = TestClient(create_app(st))
    body = c.post(
        "/api/models", json={"base_url": "https://new.example/v1", "api_key": ""}
    ).json()
    assert body["ok"] is True
    assert captured == {
        "base_url": "https://new.example/v1",
        "api_key": "sk-old",
    }


def test_models_endpoint_reports_failure_and_missing_support(tmp_path):
    st, _ = _state(
        tmp_path,
        provider=_FakeProvider(
            None, error=ProviderError("Đọc danh sách model thất bại (401): bad key")
        ),
    )
    c = TestClient(create_app(st))
    body = c.post("/api/models", json={}).json()
    assert body["ok"] is False and body["models"] == []
    assert "401" in body["detail"]

    class Legacy:
        pass

    st2, _ = _state(tmp_path, provider=Legacy())
    body = TestClient(create_app(st2)).post("/api/models", json={}).json()
    assert body["ok"] is False and "không hỗ trợ quét" in body["detail"]


def test_model_check_endpoint_returns_latency_and_records_request(tmp_path):
    captured = {}

    class P:
        def __init__(self, cfg):
            captured["base_url"] = cfg.api.base_url
            captured["api_key"] = cfg.api.api_key

        def check_model(self, model, *, kind="chat", voice=""):
            captured.update(model=model, kind=kind, voice=voice)
            return ModelCheckResult(True, "Model chat 'm1' phản hồi OK.", 87)

    st, _ = _state(tmp_path, provider=P)
    c = TestClient(create_app(st))
    body = c.post(
        "/api/models/check",
        json={
            "kind": "chat",
            "model": "m1",
            "base_url": "https://new.example/v1",
            "api_key": "sk-new",
            "voice": "alloy",
        },
    ).json()
    assert body["ok"] is True
    assert body["detail"] == "Model chat 'm1' phản hồi OK. (87 ms)"
    assert body["latency_ms"] == 87
    assert captured == {
        "base_url": "https://new.example/v1",
        "api_key": "sk-new",
        "model": "m1",
        "kind": "chat",
        "voice": "alloy",
    }


def test_model_check_vision_blank_falls_back_to_chat_model(tmp_path):
    seen = {}

    class P:
        def __init__(self, cfg):
            pass

        def check_model(self, model, *, kind="chat", voice=""):
            seen.update(model=model, kind=kind)
            return ModelCheckResult(True, f"Model vision '{model}' đọc ảnh OK.", 5)

    st, _ = _state(tmp_path, provider=P)
    st.config.api.chat_model = "gpt-4.1-mini"
    body = TestClient(create_app(st)).post(
        "/api/models/check", json={"kind": "vision", "model": ""}
    ).json()
    assert body["ok"] is True
    assert seen == {"model": "gpt-4.1-mini", "kind": "vision"}


def test_model_check_endpoint_handles_failure_invalid_kind_and_exceptions(tmp_path):
    st, _ = _state(
        tmp_path,
        provider=_FakeProvider(
            None, result=ModelCheckResult(False, "Model chat 'x' không tồn tại.", 12)
        ),
    )
    c = TestClient(create_app(st))
    body = c.post("/api/models/check", json={"kind": "chat", "model": "x"}).json()
    assert body["ok"] is False
    assert body["detail"] == "Model chat 'x' không tồn tại. (12 ms)"

    bad = c.post("/api/models/check", json={"kind": "embedding", "model": "x"}).json()
    assert bad["ok"] is False and "không hợp lệ" in bad["detail"]

    class Raises:
        def check_model(self, model, *, kind="chat", voice=""):
            raise RuntimeError("boom")

    st2, _ = _state(tmp_path, provider=Raises())
    fail = TestClient(create_app(st2)).post(
        "/api/models/check", json={"kind": "stt", "model": "s"}
    ).json()
    assert fail["ok"] is False and "boom" in fail["detail"]


def test_model_endpoints_redact_keys_from_errors_and_results(tmp_path):
    class LeaksKey:
        def __init__(self, cfg):
            pass

        def list_models(self):
            raise RuntimeError("bad key sk-form-key and sk-old")

        def check_model(self, model, *, kind="chat", voice=""):
            return ModelCheckResult(
                False, "provider said sk-form-key / sk-old is invalid", 9
            )

    st, _ = _state(tmp_path, provider=LeaksKey)
    c = TestClient(create_app(st))
    scanned = c.post(
        "/api/models", json={"api_key": "sk-form-key"}
    ).text
    assert "sk-form-key" not in scanned and "sk-old" not in scanned and "***" in scanned

    checked = c.post(
        "/api/models/check",
        json={"kind": "chat", "model": "m1", "api_key": "sk-form-key"},
    ).text
    assert "sk-form-key" not in checked and "sk-old" not in checked and "***" in checked


def test_model_endpoints_require_token_when_lan_enabled(tmp_path):
    def mutate(cfg):
        cfg.ui.allow_lan = True
        cfg.ui.token = "tok"

    st, _ = _state(tmp_path, cfg_mutator=mutate)
    c = TestClient(create_app(st))
    assert c.post("/api/models", json={}).status_code == 401
    assert c.post("/api/models/check", json={"kind": "chat", "model": "m1"}).status_code == 401
    headers = {"X-VAT-Token": "tok"}
    assert c.post("/api/models", json={}, headers=headers).status_code == 200
    assert (
        c.post(
            "/api/models/check",
            json={"kind": "chat", "model": "m1"},
            headers=headers,
        ).status_code
        == 200
    )


def test_model_endpoints_tolerate_bad_json(tmp_path):
    st, _ = _state(tmp_path)
    c = TestClient(create_app(st))
    headers = {"content-type": "application/json"}
    assert c.post("/api/models", content="{bad", headers=headers).status_code == 200
    body = c.post(
        "/api/models/check", content="{bad", headers=headers
    ).json()
    assert body["ok"] is False and "Chưa chọn model" in body["detail"]


# ---------------------------------------------------------------------------
# UI wiring
# ---------------------------------------------------------------------------
def test_dashboard_has_scan_select_and_check_model_controls(tmp_path):
    st, _ = _state(tmp_path)
    html = TestClient(create_app(st)).get("/").text
    for marker in (
        'id="btnScanModels"',
        'id="modelBrowser"',
        'id="modelSelect"',
        'id="modelFilter"',
        'id="modelCount"',
        'id="scannedModels"',
        'id="chatModelCheck"',
        'id="sttModelCheck"',
        'id="ttsModelCheck"',
        'id="visionModelCheck"',
        'data-use-model="chatModel"',
        'data-use-model="sttModel"',
        'data-use-model="ttsModel"',
        'data-use-model="visionModel"',
        'data-check-model="chat"',
        'data-check-model="stt"',
        'data-check-model="tts"',
        'data-check-model="vision"',
        'list="scannedModels"',
        '"/api/models"',
        '"/api/models/check"',
    ):
        assert marker in html, marker
    # Các ô model vẫn giữ được giá trị cũ khi fill/collect và có nút kiểm tra riêng.
    for field in ("chatModel", "sttModel", "ttsModel", "visionModel"):
        assert html.count(f'$("{field}")') >= 2, field


def test_docs_mention_model_scan_select_and_check():
    root = Path(__file__).resolve().parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    guide = (root / "HUONG-DAN.md").read_text(encoding="utf-8")
    for key in ("v0.8.0", "Quét model từ API", "Kiểm tra model", "/api/models/check"):
        assert key in readme, key
    for key in ("v0.8.0", "Quét model từ API", "Kiểm tra model"):
        assert key in guide, key
