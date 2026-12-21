import httpx
import pytest
from vat.providers.base import ProviderError
from vat.providers.openai_compat import OpenAICompatProvider, normalize_base_url


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("https://api.openai.com/v1", "https://api.openai.com/v1"),
        ("https://api.openai.com/v1/", "https://api.openai.com/v1"),
        ("https://api.openai.com", "https://api.openai.com/v1"),
        ("https://api.openai.com/v1/chat/completions", "https://api.openai.com/v1"),
        ("api.groq.com/openai/v1", "https://api.groq.com/openai/v1"),
        ("https://openrouter.ai/api/v1/", "https://openrouter.ai/api/v1"),
        ("https://my.proxy/v1/models", "https://my.proxy/v1"),
        ("http://localhost:8080/v1", "http://localhost:8080/v1"),
    ],
)
def test_normalize(raw, expected):
    assert normalize_base_url(raw) == expected


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_chat_returns_content():
    def handler(req):
        assert req.url.path.endswith("/chat/completions")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    p = OpenAICompatProvider(
        "https://x/v1", "k", chat_model="m", stt_model="s", tts_model="t", client=_client(handler)
    )
    assert p.chat([{"role": "user", "content": "hi"}]) == "ok"


def test_chat_http_error_raises():
    def handler(req):
        return httpx.Response(401, json={"error": "bad key"})

    p = OpenAICompatProvider(
        "https://x/v1", "k", chat_model="m", stt_model="s", tts_model="t", client=_client(handler)
    )
    with pytest.raises(ProviderError) as e:
        p.chat([{"role": "user", "content": "hi"}])
    assert "401" in str(e.value)


def test_check_reports_missing_audio_endpoints():
    def handler(req):
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-4.1-mini"}]})
        return httpx.Response(404)

    p = OpenAICompatProvider(
        "https://x/v1", "k", chat_model="m", stt_model="s", tts_model="t", client=_client(handler)
    )
    status = p.check()
    assert status.chat is True
    assert status.stt is False
    assert status.tts is False


def test_transcribe_sends_multipart():
    seen = {}

    def handler(req):
        seen["ctype"] = req.headers.get("content-type", "")
        return httpx.Response(200, json={"text": "ê may", "language": "vi"})

    p = OpenAICompatProvider(
        "https://x/v1", "k", chat_model="m", stt_model="s", tts_model="t", client=_client(handler)
    )
    t = p.transcribe(b"\x00\x00" * 100)
    assert t.text == "ê may"
    assert "multipart/form-data" in seen["ctype"]


def test_speak_streams_chunks():
    def handler(req):
        return httpx.Response(200, content=b"\x01\x02\x03\x04")

    p = OpenAICompatProvider(
        "https://x/v1", "k", chat_model="m", stt_model="s", tts_model="t", client=_client(handler)
    )
    assert b"".join(p.speak("chào", voice="v")) == b"\x01\x02\x03\x04"
