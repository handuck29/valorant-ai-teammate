import httpx
import pytest

from vat.providers.base import ProviderError
from vat.providers.openai_compat import OpenAICompatProvider


def _provider(**kw):
    return OpenAICompatProvider(
        "https://x/v1", kw.pop("api_key", "k"),
        chat_model="m", stt_model="s", tts_model="t",
        client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))),
        **kw,
    )


def test_missing_key_fails_with_clear_vietnamese_message():
    p = _provider(api_key="")
    with pytest.raises(ProviderError) as exc:
        p.chat([{"role": "user", "content": "hi"}])
    msg = str(exc.value)
    assert "API key" in msg
    assert "Bearer" not in msg


def test_missing_key_blocks_transcribe_and_speak():
    p = _provider(api_key="")
    with pytest.raises(ProviderError):
        p.transcribe(b"\x00\x00", language="vi")
    with pytest.raises(ProviderError):
        list(p.speak("chào", voice="v"))


def test_missing_key_check_reports_not_ready():
    status = _provider(api_key="").check()
    assert status.chat is False
    assert "key" in status.detail.lower()


def test_blank_key_with_spaces_is_treated_as_missing():
    p = _provider(api_key="   ")
    with pytest.raises(ProviderError):
        p.chat([{"role": "user", "content": "hi"}])
