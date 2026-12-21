import pytest
from vat.pipeline.stt import STTEngine
from vat.pipeline.tts import TTSEngine, pick_engines
from vat.providers.base import ProviderError, ProviderStatus
from vat.providers.fake import FakeProvider


def test_stt_drops_hallucination():
    e = STTEngine(FakeProvider(transcript="Hãy subscribe kênh của tôi"))
    assert e.transcribe(b"\x00" * 100, source="loopback") is None


def test_stt_drops_hallucination_without_accents():
    e = STTEngine(FakeProvider(transcript="hay subscribe kenh cua toi"))
    assert e.transcribe(b"\x00" * 100, source="loopback") is None


def test_stt_drops_low_speech_prob():
    from vat.types import Transcript

    p = FakeProvider(transcript="ê may")
    p.transcribe = lambda *a, **k: Transcript(text="ê may", no_speech_prob=0.9)
    assert STTEngine(p).transcribe(b"\x00" * 10, source="mic") is None


def test_stt_drops_empty():
    e = STTEngine(FakeProvider(transcript="   "))
    assert e.transcribe(b"\x00" * 100, source="mic") is None
    assert e.transcribe(b"", source="mic") is None


def test_stt_keeps_real_speech():
    e = STTEngine(FakeProvider(transcript="ê may vào A đi"))
    t = e.transcribe(b"\x00" * 100, source="mic")
    assert t.text == "ê may vào A đi" and t.source == "mic"


def test_stt_sends_game_prompt():
    seen = {}

    class Recorder(FakeProvider):
        def transcribe(self, pcm, *, language="vi", prompt=""):
            seen["prompt"] = prompt
            return super().transcribe(pcm, language=language, prompt=prompt)

    STTEngine(Recorder(transcript="ê may")).transcribe(b"\x00" * 10, source="mic")
    assert "Valorant" in seen["prompt"] and "Jett" in seen["prompt"]


def test_stt_falls_back_to_local(monkeypatch):
    class NoAudio(FakeProvider):
        def transcribe(self, *a, **kw):
            raise ProviderError("404")

    monkeypatch.setattr("vat.pipeline.stt._local_transcribe", lambda pcm, **kw: "ok local")
    e = STTEngine(NoAudio())
    t = e.transcribe(b"\x00" * 100, source="mic")
    assert t.text == "ok local" and t.source == "mic"


def test_stt_local_failure_returns_none(monkeypatch):
    class NoAudio(FakeProvider):
        def transcribe(self, *a, **kw):
            raise ProviderError("404")

    def boom(pcm, **kw):
        raise RuntimeError("no model")

    monkeypatch.setattr("vat.pipeline.stt._local_transcribe", boom)
    assert STTEngine(NoAudio()).transcribe(b"\x00" * 100, source="mic") is None


def test_stt_reports_error_when_both_paths_fail(monkeypatch):
    """User must see why May cannot hear, not just an empty log line."""

    class NoAudio(FakeProvider):
        def transcribe(self, *a, **kw):
            raise ProviderError("404")

    def boom(pcm, **kw):
        raise RuntimeError("no model")

    monkeypatch.setattr("vat.pipeline.stt._local_transcribe", boom)
    seen: list[str] = []
    STTEngine(NoAudio(), on_error=seen.append).transcribe(b"\x00" * 100, source="mic")
    assert len(seen) == 1
    assert "faster-whisper" in seen[0]


def test_stt_stays_quiet_when_fallback_works(monkeypatch):
    class NoAudio(FakeProvider):
        def transcribe(self, *a, **kw):
            raise ProviderError("404")

    monkeypatch.setattr("vat.pipeline.stt._local_transcribe", lambda pcm, **kw: "ok local")
    seen: list[str] = []
    STTEngine(NoAudio(), on_error=seen.append).transcribe(b"\x00" * 100, source="mic")
    assert seen == []



def test_tts_uses_api_when_it_works():
    p = FakeProvider(pcm=b"pcm")
    assert b"".join(TTSEngine(p, voice="v").speak("chào")) == b"pcm"


def test_tts_empty_text_yields_nothing():
    assert list(TTSEngine(FakeProvider(), voice="v").speak("  ")) == []


def test_tts_falls_back_to_edge(monkeypatch):
    class NoTTS(FakeProvider):
        def speak(self, *a, **kw):
            raise ProviderError("404")
            yield b""

    monkeypatch.setattr("vat.pipeline.tts._edge_speak", lambda text, voice: iter([b"pcm"]))
    e = TTSEngine(NoTTS(), voice="vi-VN-HoaiMyNeural")
    assert b"".join(e.speak("chào")) == b"pcm"


def test_tts_fallback_raises_helpful_error(monkeypatch):
    class NoTTS(FakeProvider):
        def speak(self, *a, **kw):
            raise ProviderError("404")
            yield b""

    def missing(text, voice):
        raise ProviderError("Cài bằng: pip install edge-tts")
        yield b""

    monkeypatch.setattr("vat.pipeline.tts._edge_speak", missing)
    with pytest.raises(ProviderError) as e:
        list(TTSEngine(NoTTS()).speak("chào"))
    assert "pip install" in str(e.value)


def test_pick_engines_reports_local_when_api_missing():
    s = pick_engines(ProviderStatus(chat=True, stt=False, tts=False, models=[], detail=""))
    assert s == "stt=local, tts=local"


def test_pick_engines_reports_api_when_present():
    s = pick_engines(ProviderStatus(chat=True, stt=True, tts=True, models=[], detail=""))
    assert s == "stt=api, tts=api"
