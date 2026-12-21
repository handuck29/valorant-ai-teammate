from vat.util.text import cap_words, clean_for_speech, normalize, tokens


def test_normalize_strips_diacritics_and_punctuation():
    assert normalize("Ê May, mày ở đâu?") == "e may may o dau"


def test_tokens_split():
    assert tokens("Ê May ơi!") == ["e", "may", "oi"]


def test_cap_words():
    assert cap_words("một hai ba bốn năm sáu", limit=3) == "một hai ba"


def test_clean_for_speech_removes_markdown():
    assert clean_for_speech('**May** nói: "ok" 🎯') == "May nói: ok"


def test_normalize_keeps_digits():
    assert normalize("vào A site 2") == "vao a site 2"
