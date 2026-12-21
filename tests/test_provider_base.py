from vat.providers.fake import FakeProvider


def test_fake_records_calls():
    p = FakeProvider(transcript="ê may", reply="ok", pcm=b"\x00\x01")
    t = p.transcribe(b"\x00" * 320, language="vi")
    assert t.text == "ê may"
    assert list(p.speak("ok", voice="v")) == [b"\x00\x01"]
    assert p.calls == ["transcribe", "speak"]


def test_status_all_true():
    assert FakeProvider().check().chat is True
