"""Gửi ảnh chụp màn hình cho model vision qua /chat/completions."""

import base64
import json

import httpx
import pytest
from vat.providers.base import ProviderError
from vat.providers.openai_compat import (
    OpenAICompatProvider,
    attach_image,
    image_data_url,
)

JPEG = b"\xff\xd8\xff\xe0fake-jpeg\xff\xd9"
BASE_MESSAGES = [
    {"role": "system", "content": "Bạn là May."},
    {"role": "user", "content": "May ơi xem màn hình"},
]


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _provider(handler, **kwargs):
    opts = dict(
        chat_model="chat-m",
        stt_model="s",
        tts_model="t",
        client=_client(handler),
    )
    opts.update(kwargs)
    return OpenAICompatProvider("https://x/v1", "k", **opts)


def test_image_data_url_is_base64_jpeg():
    url = image_data_url(JPEG)
    assert url.startswith("data:image/jpeg;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == JPEG


def test_attach_image_adds_image_url_part_to_last_user_turn():
    out = attach_image(BASE_MESSAGES, JPEG, detail="low")
    assert len(out) == 2
    last = out[-1]
    assert last["role"] == "user" and isinstance(last["content"], list)
    text, image = last["content"]
    assert text == {"type": "text", "text": "May ơi xem màn hình"}
    assert image["type"] == "image_url"
    assert image["image_url"]["url"] == image_data_url(JPEG)
    assert image["image_url"]["detail"] == "low"


def test_attach_image_does_not_mutate_input():
    snapshot = json.dumps(BASE_MESSAGES, ensure_ascii=False)
    out = attach_image(BASE_MESSAGES, JPEG)
    assert json.dumps(BASE_MESSAGES, ensure_ascii=False) == snapshot
    assert isinstance(out[-1]["content"], list)
    assert out is not BASE_MESSAGES and out[-1] is not BASE_MESSAGES[-1]


def test_attach_image_defaults_to_auto_and_rejects_unknown_detail():
    assert attach_image(BASE_MESSAGES, JPEG)[-1]["content"][-1]["image_url"]["detail"] == "auto"
    weird = attach_image(BASE_MESSAGES, JPEG, detail="ultra")
    assert weird[-1]["content"][-1]["image_url"]["detail"] == "auto"


def test_attach_image_targets_last_user_message_not_assistant():
    msgs = [
        {"role": "user", "content": "câu 1"},
        {"role": "assistant", "content": "trả lời"},
        {"role": "user", "content": "câu 2"},
    ]
    out = attach_image(msgs, JPEG, detail="high")
    assert out[0]["content"] == "câu 1"
    assert out[2]["content"][0]["text"] == "câu 2"
    assert out[2]["content"][1]["image_url"]["detail"] == "high"


def test_attach_image_appends_user_turn_when_none_exists():
    out = attach_image([{"role": "system", "content": "p"}], JPEG)
    assert out[-1]["role"] == "user" and out[-1]["content"][-1]["type"] == "image_url"


def test_attach_image_keeps_existing_parts_list():
    msgs = [{"role": "user", "content": [{"type": "text", "text": "có sẵn"}]}]
    out = attach_image(msgs, JPEG)
    assert out[-1]["content"][0] == {"type": "text", "text": "có sẵn"}
    assert out[-1]["content"][-1]["type"] == "image_url"
    # original list must not be modified either
    assert len(msgs[0]["content"]) == 1


def test_chat_image_sends_model_messages_and_image_payload():
    seen = {}

    def handler(req):
        seen["path"] = req.url.path
        seen["auth"] = req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"say":"ok"}'}}],
                "usage": {"prompt_tokens": 900, "completion_tokens": 12},
            },
        )

    p = _provider(handler)
    out = p.chat_image(BASE_MESSAGES, JPEG, model="vision-x", detail="low")
    assert out == '{"say":"ok"}'
    assert seen["path"] == "/v1/chat/completions"
    assert seen["auth"] == "Bearer k"
    body = seen["body"]
    assert body["model"] == "vision-x"
    assert body["temperature"] == 0.4 and body["max_tokens"] == 120
    last = body["messages"][-1]
    assert last["content"][0] == {"type": "text", "text": "May ơi xem màn hình"}
    assert last["content"][1]["image_url"]["url"] == image_data_url(JPEG)
    assert last["content"][1]["image_url"]["detail"] == "low"
    assert p.last_usage == {"prompt_tokens": 900, "completion_tokens": 12}


@pytest.mark.parametrize(
    "value,expected", [(220, 220), (0, 1), (99999, 4096), ("x", 120), (None, 120)]
)
def test_chat_image_honours_and_clamps_max_tokens(value, expected):
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    p = _provider(handler)
    assert p.chat_image(BASE_MESSAGES, JPEG, max_tokens=value) == "ok"
    assert seen["body"]["max_tokens"] == expected


def test_chat_image_empty_model_falls_back_to_chat_model():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    p = _provider(handler)
    assert p.chat_image(BASE_MESSAGES, JPEG) == "ok"
    assert seen["body"]["model"] == "chat-m"
    assert seen["body"]["messages"][-1]["content"][-1]["image_url"]["detail"] == "auto"
    assert p.last_usage == {}


def test_chat_image_requires_api_key_without_network():
    def handler(req):
        raise AssertionError("không được gọi mạng khi thiếu key")

    p = OpenAICompatProvider(
        "https://x/v1", "", chat_model="m", stt_model="s", tts_model="t", client=_client(handler)
    )
    with pytest.raises(ProviderError) as info:
        p.chat_image(BASE_MESSAGES, JPEG)
    assert "API key" in str(info.value)


def test_chat_image_rejects_empty_frame_without_network():
    def handler(req):
        raise AssertionError("không được gọi mạng khi không có ảnh")

    p = _provider(handler)
    with pytest.raises(ProviderError) as info:
        p.chat_image(BASE_MESSAGES, b"")
    assert "ảnh" in str(info.value)


@pytest.mark.parametrize("status", [400, 404, 415, 422])
def test_chat_image_vision_model_hint_on_client_errors(status):
    def handler(req):
        return httpx.Response(status, json={"error": {"message": "bad"}})

    p = _provider(handler)
    with pytest.raises(ProviderError) as info:
        p.chat_image(BASE_MESSAGES, JPEG, model="text-only")
    msg = str(info.value)
    assert str(status) in msg
    assert "text-only" in msg and "vision" in msg


def test_chat_image_other_http_errors_use_standard_message():
    def handler(req):
        return httpx.Response(429, json={"error": "rate limited"})

    p = _provider(handler)
    with pytest.raises(ProviderError) as info:
        p.chat_image(BASE_MESSAGES, JPEG)
    msg = str(info.value)
    assert "429" in msg and "tốc độ" in msg
    assert "vision" not in msg


def test_chat_image_network_error_is_wrapped():
    def handler(req):
        raise httpx.ConnectError("offline", request=req)

    p = _provider(handler)
    with pytest.raises(ProviderError) as info:
        p.chat_image(BASE_MESSAGES, JPEG)
    assert "xem hình" in str(info.value)
