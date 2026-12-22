# Kế hoạch triển khai: Đồng đội AI "May" trong Valorant

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Xây app Windows nghe voice chat Valorant, nhận ra khi được gọi "May" (hoặc tên nhân vật / nickname), trả lời bằng giọng nói phát vào mic ảo, luôn tự nhận là AI.

**Architecture:** Pipeline tuần tự STT → Gate → LLM → Identity Guard → TTS, chạy trong một tiến trình Python có dashboard web cục bộ. Hai nguồn âm thanh (loopback game + mic thật) đi vào cùng bộ lọc, giọng TTS được trộn với mic thật rồi đẩy vào VB-Cable. Mọi thứ chạy được không cần Windows ở tầng logic nhờ inject provider/audio giả.

**Tech Stack:** Python 3.11+, httpx, numpy, sounddevice, PyAudioWPatch, soxr, webrtcvad-wheels, FastAPI + uvicorn, pytest.

**Spec:** `docs/2026-12-21-design.md`

**Trạng thái (2026-12-22):** đã triển khai xong Task 1–18 + Task 19 (PC Agent); bổ sung sau kế hoạch: overlay vẽ chữ/đồng hồ bom (`vat.draw`, mặc định tắt, cảnh báo Vanguard) và chế độ quán net `audio.output_mode = auto|cable|speakers` (không có VB-Cable thì TTS ra tai nghe, không đụng mic). `python -m pytest -q` → 360 passed. Các ô `[ ]` bên dưới giữ nguyên như kế hoạch gốc; những chỗ lệch so với kế hoạch: dashboard dùng Starlette (không phải FastAPI), `vat.setup_check` là module trong package (scripts/setup_check.py chỉ là wrapper), thêm `python -m vat --offline`. Phần âm thanh thật (Task 10–14, 17) chỉ kiểm chứng được trên Windows qua `python -m vat --check`.

**Sửa sau khi rà soát (cùng ngày, chưa test trên Windows thật):** loopback callback xử lý sai stereo interleaved (STT bị rối), WAV trong `--check` ghi stereo thành mono, watchdog nhận tên cable rỗng nên đẩy mic ra loa mặc định, dashboard đổi Base URL/API key/model không tới provider đang chạy, chế độ offline không dùng chung state dashboard (mute/ép nói vô hiệu), và `budget_usd` chưa bao giờ được thực thi. Tất cả đã có test và commit.

## Global Constraints

- Python >= 3.11.
- Chỉ Windows cho tầng âm thanh thật; toàn bộ tầng logic phải chạy và test được trên Linux/Android.
- Không hook bàn phím toàn cục mặc định; hotkey phải tắt trong config.
- Không đọc/ghi bộ nhớ tiến trình game, không overlay trong game.
- AI tên mặc định `may`; giọng mặc định nữ `vi-VN-HoaiMyNeural`; đổi được trong dashboard.
- API dạng OpenAI-compatible: `base_url` + `api_key` + tên model do người dùng nhập.
- Mọi câu AI nói: tối đa 15 từ, 1–2 câu, tiếng Việt.
- AI không bao giờ được nói mình là người.
- Mic người dùng phải luôn còn tiếng; bypass và watchdog là bắt buộc.
- Không log API key ra file log hay dashboard.

## Review Focus

1. **Tên gọi trùng nghĩa khác** — "may mắn", "mai mốt", "hai thằng" không được kích hoạt May. Test ở Task 3.
2. **LLM trả không phải JSON** — model trả prose/markdown vẫn phải ra câu nói hợp lệ, không crash. Test ở Task 7.
3. **`base_url` sai dạng** — có/không có `/v1`, có `/` cuối, có `/chat/completions` dư; phải chuẩn hoá và không nhân đôi path. Test ở Task 6.
4. **API thiếu endpoint audio** — `/audio/speech` hoặc `/audio/transcriptions` trả 404/403 phải chuyển dự phòng, không chết app. Test ở Task 15.
5. **App crash giữa lượt** — mic vẫn phải đi tiếp vào cable; watchdog không được chết theo tiến trình chính. Test ở Task 14.

---

## Cấu trúc file

```
valorant-ai-teammate/
├── pyproject.toml
├── README.md
├── .gitignore
├── .env.example
├── config.example.toml
├── persona.example.md
├── docs/2026-12-21-design.md
├── docs/superpowers/plans/2026-12-21-may-valorant.md
├── src/vat/
│   ├── __init__.py
│   ├── __main__.py
│   ├── types.py
│   ├── config.py
│   ├── util/text.py
│   ├── util/logging.py
│   ├── pipeline/gate.py
│   ├── pipeline/identity_guard.py
│   ├── pipeline/brain.py
│   ├── pipeline/session.py
│   ├── pipeline/orchestrator.py
│   ├── pipeline/stt.py
│   ├── pipeline/tts.py
│   ├── providers/base.py
│   ├── providers/openai_compat.py
│   ├── providers/fake.py
│   ├── audio/devices.py
│   ├── audio/ring.py
│   ├── audio/vad.py
│   ├── audio/capture.py
│   ├── audio/mixer.py
│   ├── audio/echo_guard.py
│   ├── audio/helper.py
│   ├── ui/server.py
│   └── ui/static/index.html
├── scripts/setup_check.py
├── scripts/build_exe.ps1
└── tests/
```

---

## Task 1: Khung dự án, config và kiểu dữ liệu chung

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `config.example.toml`, `src/vat/__init__.py`, `src/vat/types.py`, `src/vat/config.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `vat.types.Transcript(text: str, language: str, no_speech_prob: float, source: str)`
  - `vat.types.Reply(say: str, should_speak: bool, reason: str)`
  - `vat.config.AppConfig` với các trường `api`, `may`, `audio`, `gate`, `ui`, `watchdog`
  - `vat.config.load_config(path: Path | None = None) -> AppConfig`
  - `vat.config.save_config(cfg: AppConfig, path: Path | None = None) -> Path`
  - `vat.config.default_config_path() -> Path`

- [ ] **Step 1: Khởi tạo repo và file dự án**

```bash
cd /data/user/0/ai.antigem/files/home/projects/valorant-ai-teammate
git init
mkdir -p src/vat/{util,pipeline,providers,audio,ui/static} tests scripts
```

`pyproject.toml`:

```toml
[project]
name = "vat"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
  "httpx>=0.27",
  "numpy>=1.26",
  "fastapi>=0.110",
  "uvicorn>=0.29",
  "tomli-w>=1.0",
  "python-dotenv>=1.0",
]

[project.optional-dependencies]
windows = ["sounddevice>=0.4", "PyAudioWPatch>=0.2.12.9", "soxr>=0.3", "webrtcvad-wheels>=2.0"]
dev = ["pytest>=8.0"]

[project.scripts]
vat = "vat.__main__:main"

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]
```

`.gitignore`: `.venv/`, `__pycache__/`, `.env`, `config.toml`, `logs/`, `state.json`, `*.spec`, `dist/`, `build/`.

`.env.example`: `VAT_API_KEY=`.

- [ ] **Step 2: Viết test config (đang fail)**

`tests/test_config.py`:

```python
from pathlib import Path
from vat.config import AppConfig, load_config, save_config


def test_defaults(tmp_path: Path):
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.api.base_url == "https://api.openai.com/v1"
    assert cfg.may.name == "may"
    assert cfg.may.variants == ["mây", "em may", "bé may", "chị may", "con may", "may ơi", "ê may"]
    assert cfg.api.tts_voice == "vi-VN-HoaiMyNeural"
    assert cfg.gate.cooldown_s == 2.5
    assert cfg.gate.max_per_10min == 12
    assert cfg.ui.host == "127.0.0.1"
    assert cfg.ui.port == 8787
    assert cfg.ui.allow_lan is False
    assert cfg.watchdog is True


def test_roundtrip(tmp_path: Path):
    cfg = load_config(tmp_path / "missing.toml")
    cfg.may.nickname = "Bin"
    cfg.api.base_url = "https://openrouter.ai/api/v1"
    path = save_config(cfg, tmp_path / "config.toml")
    again = load_config(path)
    assert again.may.nickname == "Bin"
    assert again.api.base_url == "https://openrouter.ai/api/v1"


def test_api_key_from_env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VAT_API_KEY", "sk-test")
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.api.api_key == "sk-test"
```

- [ ] **Step 3: Chạy test để thấy fail**

Run: `cd /data/user/0/ai.antigem/files/home/projects/valorant-ai-teammate && python -m pytest tests/test_config.py -v`
Expected: FAIL `ModuleNotFoundError: No module named 'vat.config'`

- [ ] **Step 4: Viết `src/vat/types.py`**

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str = "vi"
    no_speech_prob: float = 0.0
    source: str = "loopback"


@dataclass(frozen=True)
class Reply:
    say: str
    should_speak: bool = True
    reason: str = ""
```

- [ ] **Step 5: Viết `src/vat/config.py`**

Dataclass lồng nhau, mỗi nhóm một `@dataclass`; `load_config` đọc TOML nếu có (dùng `tomllib`), thiếu file thì dùng mặc định, sau đó phủ `VAT_API_KEY` từ env nếu `api.api_key` rỗng. `save_config` ghi TOML bằng `tomli_w`, tạo thư mục cha. Đường dẫn mặc định: `Path.cwd() / "config.toml"`.

Các trường bắt buộc:

| Dataclass | Trường và mặc định |
|---|---|
| `ApiConfig` | `base_url="https://api.openai.com/v1"`, `api_key=""`, `chat_model="gpt-4.1-mini"`, `stt_model="whisper-1"`, `tts_model="gpt-4o-mini-tts"`, `tts_voice="vi-VN-HoaiMyNeural"`, `timeout_s=20.0` |
| `MayConfig` | `name="may"`, `variants=[...7 mục như test...]`, `agent=""`, `nickname=""`, `teammates=[]` |
| `AudioConfig` | `loopback_device=""`, `mic_device=""`, `cable_device=""`, `sample_rate=48000` |
| `GateConfig` | `cooldown_s=2.5`, `max_per_10min=12`, `min_speech_s=0.4`, `end_silence_s=0.5`, `max_utterance_s=12.0`, `vad_aggressiveness=2`, `energy_floor=0.005` |
| `UiConfig` | `host="127.0.0.1"`, `port=8787`, `allow_lan=False`, `token=""` |
| `AppConfig` | 5 nhóm trên + `watchdog=True` |

- [ ] **Step 6: Chạy test, phải pass**

Run: `python -m pytest tests/test_config.py -v`
Expected: 3 passed

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml .gitignore .env.example src tests
git commit -m "feat: project scaffold, config and shared types"
```

---

## Task 2: Chuẩn hoá tiếng Việt

**Files:**
- Create: `src/vat/util/text.py`, `tests/test_text.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `strip_diacritics(s: str) -> str`
  - `normalize(s: str) -> str` (lowercase, bỏ dấu, chỉ giữ chữ+số, gộp khoảng trắng)
  - `tokens(s: str) -> list[str]`
  - `cap_words(text: str, limit: int = 15) -> str`
  - `clean_for_speech(text: str) -> str` (bỏ markdown, ngoặc kép, emoji)

- [ ] **Step 1: Viết test (đang fail)**

```python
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
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_text.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/util/text.py`**

`strip_diacritics` dùng bảng thay thế cho các nguyên âm tiếng Việt (aàáảãạăằắẳẵặâầấẩẫậ, eê, i, oôơ, uư, y, d) — không dùng `unicodedata.normalize("NFD")` một mình vì cần xử lý `đ`. `normalize` = strip_diacritics → lower → `re.sub(r"[^a-z0-9]+", " ", ...)` → strip → gộp khoảng trắng. `clean_for_speech` bỏ `*`, `` ` ``, `#`, cặp `"` `'` bao ngoài, emoji ngoài BMP, gộp khoảng trắng.

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_text.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/util/text.py tests/test_text.py
git commit -m "feat: Vietnamese text normalization"
```

---

## Task 3: Gate phát hiện tên gọi

**Files:**
- Create: `src/vat/pipeline/gate.py`, `tests/test_gate.py`

**Interfaces:**
- Consumes: `vat.config.MayConfig`, `vat.util.text.tokens`, `vat.util.text.normalize`.
- Produces:
  - `vat.pipeline.gate.GateResult(triggered: bool, reason: str)` với `reason` ∈ `{"name","agent","nickname","identity","none"}`
  - `vat.pipeline.gate.Gate(may: MayConfig)`
  - `Gate.check(text: str) -> GateResult`
  - `Gate.set_context(*, agent: str | None = None, nickname: str | None = None, teammates: list[str] | None = None) -> None`
  - `vat.pipeline.gate.NEGATIVE_FOLLOWERS: set[str] = {"man", "va", "ao", "rui"}`

- [ ] **Step 1: Viết test (đang fail)**

```python
import pytest
from vat.config import MayConfig
from vat.pipeline.gate import Gate


@pytest.fixture
def gate():
    return Gate(MayConfig())


def test_name_trigger(gate):
    assert gate.check("ê may ơi vào A đi").triggered


def test_variant_trigger(gate):
    assert gate.check("bé may ơi cứu tao").triggered


def test_no_false_positive_mai(gate):
    assert not gate.check("mai mốt tính sau").triggered


def test_no_false_positive_hai(gate):
    assert not gate.check("hai thằng kia đâu rồi").triggered


def test_no_false_positive_may_man(gate):
    assert not gate.check("may mắn thật").triggered


def test_no_substring_match(gate):
    assert not gate.check("thằng cha đó chơi hay vãi").triggered


def test_agent_and_nickname(gate):
    gate.set_context(agent="Jett", nickname="Bin")
    assert gate.check("jett ơi rotate đi").reason == "agent"
    assert gate.check("bin ơi mua súng").reason == "nickname"


def test_identity_beats_name(gate):
    assert gate.check("may là ai vậy").reason == "identity"
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_gate.py -v`
Expected: FAIL `ModuleNotFoundError: No module named 'vat.pipeline.gate'`

- [ ] **Step 3: Viết `src/vat/pipeline/gate.py`**

Thuật toán: `norm_tokens = tokens(text)`; duyệt từng tên gọi (đã `tokens()`), tìm dãy con khớp tại vị trí `i`; nếu `norm_tokens[i+len(name)]` nằm trong `NEGATIVE_FOLLOWERS` thì bỏ qua match đó. Ưu tiên kiểm tra mẫu danh tính trước, rồi `name`/`variants`, rồi `agent`, rồi `nickname`, rồi `teammates`. Mẫu danh tính: `["may la ai", "la ai day", "may la bot", "bot a", "may co phai nguoi", "nguoi that khong", "may la nguoi a"]` so khớp dãy con trên `norm_tokens`.

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_gate.py -v`
Expected: 8 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/pipeline/gate.py tests/test_gate.py
git commit -m "feat: name gate with false-positive guards"
```

---

## Task 4: Bộ bảo vệ danh tính

**Files:**
- Create: `src/vat/pipeline/identity_guard.py`, `tests/test_identity_guard.py`

**Interfaces:**
- Consumes: `vat.util.text.normalize`, `vat.util.text.tokens`.
- Produces:
  - `is_identity_question(text: str) -> bool`
  - `enforce_identity(reply: str, *, is_question: bool, ai_name: str) -> str`
  - `SAFE_IDENTITY_LINE: str = "Mình là {name}, AI nói qua mic."`

- [ ] **Step 1: Viết test (đang fail)**

```python
from vat.pipeline.identity_guard import enforce_identity, is_identity_question


def test_detects_question():
    assert is_identity_question("mày là ai vậy")
    assert is_identity_question("bot à")
    assert not is_identity_question("vào A đi")


def test_forces_disclosure():
    out = enforce_identity("Tao là người mà", is_question=True, ai_name="May")
    assert out.startswith("Mình là May, AI")


def test_keeps_good_reply():
    out = enforce_identity("Mình là May, AI nói qua mic.", is_question=True, ai_name="May")
    assert out == "Mình là May, AI nói qua mic."


def test_untouched_when_not_question():
    assert enforce_identity("ok vào A", is_question=False, ai_name="May") == "ok vào A"


def test_denial_is_replaced():
    out = enforce_identity("tao là người thật", is_question=True, ai_name="May")
    assert "người thật" not in out
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_identity_guard.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/pipeline/identity_guard.py`**

`is_identity_question` dùng cùng bộ mẫu với Gate. `enforce_identity`: nếu không phải câu hỏi → trả nguyên. Nếu phải: chuẩn hoá reply; nếu chứa `normalize(ai_name)` và token `ai` → trả nguyên; nếu chứa mẫu phủ nhận (`nguoi that`, `tao la nguoi`, `khong phai ai`) → trả `SAFE_IDENTITY_LINE.format(name=ai_name)`; còn lại → ghép `SAFE_IDENTITY_LINE + " " + reply`.

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_identity_guard.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/pipeline/identity_guard.py tests/test_identity_guard.py
git commit -m "feat: deterministic AI identity disclosure guard"
```

---

## Task 5: Interface provider và provider giả

**Files:**
- Create: `src/vat/providers/__init__.py`, `src/vat/providers/base.py`, `src/vat/providers/fake.py`, `tests/test_provider_base.py`

**Interfaces:**
- Consumes: `vat.types.Transcript`.
- Produces:
  - `ProviderError(Exception)`
  - `ProviderStatus(chat: bool, stt: bool, tts: bool, models: list[str], detail: str)`
  - `Provider` Protocol với `check() -> ProviderStatus`, `transcribe(pcm: bytes, *, language: str = "vi", prompt: str = "") -> Transcript`, `chat(messages: list[dict]) -> str`, `speak(text: str, *, voice: str) -> Iterator[bytes]`
  - `FakeProvider(transcript: str = "", reply: str = "", pcm: bytes = b"")` với `calls: list[str]` ghi lại thứ tự gọi

- [ ] **Step 1: Viết test (đang fail)**

```python
from vat.providers.fake import FakeProvider


def test_fake_records_calls():
    p = FakeProvider(transcript="ê may", reply="ok", pcm=b"\x00\x01")
    t = p.transcribe(b"\x00" * 320, language="vi")
    assert t.text == "ê may"
    assert list(p.speak("ok", voice="v")) == [b"\x00\x01"]
    assert p.calls == ["transcribe", "speak"]


def test_status_all_true():
    assert FakeProvider().check().chat is True
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_provider_base.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `base.py` và `fake.py`**

`base.py`: `@dataclass ProviderStatus`, `class ProviderError(Exception)`, `class Provider(Protocol)` như trên. `fake.py`: `FakeProvider` lưu tham số, `calls` list, `check()` trả `ProviderStatus(True, True, True, [], "fake")`.

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_provider_base.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/providers tests/test_provider_base.py
git commit -m "feat: provider protocol and fake provider"
```

---

## Task 6: Client OpenAI-compatible (chuẩn hoá base URL)

**Files:**
- Create: `src/vat/providers/openai_compat.py`, `tests/test_openai_compat.py`

**Interfaces:**
- Consumes: `ProviderError`, `ProviderStatus`, `vat.types.Transcript`.
- Produces:
  - `normalize_base_url(url: str) -> str` — thêm `https://` nếu thiếu scheme, bỏ `/` cuối, bỏ hậu tố `/chat/completions`, `/audio/transcriptions`, `/audio/speech`, `/models`, đảm bảo kết thúc bằng `/v1` nếu URL chưa có phiên bản
  - `OpenAICompatProvider(base_url, api_key, *, chat_model, stt_model, tts_model, timeout_s=20.0, client=None)`
  - `.check() -> ProviderStatus`
  - `.chat(messages) -> str`
  - `.transcribe(pcm, *, language="vi", prompt="") -> Transcript`
  - `.speak(text, *, voice) -> Iterator[bytes]`
  - `.last_usage: dict` — usage của lần gọi chat gần nhất (`prompt_tokens`, `completion_tokens`, hoặc `{}` nếu API không trả)

- [ ] **Step 1: Viết test (đang fail)**

```python
import httpx
import pytest
from vat.providers.openai_compat import OpenAICompatProvider, normalize_base_url
from vat.providers.base import ProviderError


@pytest.mark.parametrize("raw,expected", [
    ("https://api.openai.com/v1", "https://api.openai.com/v1"),
    ("https://api.openai.com/v1/", "https://api.openai.com/v1"),
    ("https://api.openai.com", "https://api.openai.com/v1"),
    ("https://api.openai.com/v1/chat/completions", "https://api.openai.com/v1"),
    ("api.groq.com/openai/v1", "https://api.groq.com/openai/v1"),
    ("https://openrouter.ai/api/v1/", "https://openrouter.ai/api/v1"),
])
def test_normalize(raw, expected):
    assert normalize_base_url(raw) == expected


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_chat_returns_content():
    def handler(req):
        assert req.url.path.endswith("/chat/completions")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    p = OpenAICompatProvider("https://x/v1", "k", chat_model="m", stt_model="s",
                             tts_model="t", client=_client(handler))
    assert p.chat([{"role": "user", "content": "hi"}]) == "ok"


def test_chat_http_error_raises():
    def handler(req):
        return httpx.Response(401, json={"error": "bad key"})

    p = OpenAICompatProvider("https://x/v1", "k", chat_model="m", stt_model="s",
                             tts_model="t", client=_client(handler))
    with pytest.raises(ProviderError):
        p.chat([{"role": "user", "content": "hi"}])


def test_check_reports_missing_audio_endpoints():
    def handler(req):
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-4.1-mini"}]})
        return httpx.Response(404)

    p = OpenAICompatProvider("https://x/v1", "k", chat_model="m", stt_model="s",
                             tts_model="t", client=_client(handler))
    status = p.check()
    assert status.chat is True
    assert status.stt is False
    assert status.tts is False
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_openai_compat.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/providers/openai_compat.py`**

Dùng `httpx.Client` (truyền vào được để test). Header `Authorization: Bearer {key}`. `chat` POST `/chat/completions` với `{"model": chat_model, "messages": messages, "temperature": 0.8, "max_tokens": 120}`. `transcribe` POST multipart `/audio/transcriptions` với `file=("audio.wav", wav_bytes)`, `model`, `language`, `response_format="json"`, đọc `text` và `no_speech_prob` nếu có. `speak` POST `/audio/speech` với `{"model", "voice", "input", "response_format": "pcm"}`, stream từng chunk 4KB. `check` gọi `/models`; nếu 200 → `chat=True`; rồi HEAD/POST rỗng tới `/audio/speech` và `/audio/transcriptions` để dò 404/403 → `False`. Mọi lỗi HTTP/mạng bọc thành `ProviderError` với thông điệp tiếng Việt kèm status code. Cần helper `pcm_to_wav(pcm: bytes, sample_rate: int = 16000) -> bytes` dùng `wave` + `io.BytesIO`.

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_openai_compat.py -v`
Expected: 10 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/providers/openai_compat.py tests/test_openai_compat.py
git commit -m "feat: OpenAI-compatible provider with base URL normalization"
```

---

## Task 7: Brain — prompt, parse và cắt câu

**Files:**
- Create: `src/vat/pipeline/brain.py`, `persona.example.md`, `tests/test_brain.py`

**Interfaces:**
- Consumes: `vat.types.Reply`, `vat.util.text.clean_for_speech`, `vat.util.text.cap_words`, `vat.pipeline.identity_guard.enforce_identity`.
- Produces:
  - `TurnContext(heard, speaker, agent, nickname, teammates, map_name, side, score, round_no, history, is_identity_question)`
  - `build_messages(ctx: TurnContext, persona: str, ai_name: str) -> list[dict]`
  - `parse_reply(raw: str, *, ai_name: str, is_identity_question: bool) -> Reply`
  - `load_persona(path: Path | None = None) -> str`

- [ ] **Step 1: Viết test (đang fail)**

```python
from vat.pipeline.brain import TurnContext, build_messages, parse_reply


def _ctx(**kw):
    base = dict(heard="ê may vào A đi", speaker="Bin", agent="Jett", nickname="Bin",
                teammates=["Bin", "Khoa"], map_name="Ascent", side="tấn công",
                score="3-2", round_no=6, history=[], is_identity_question=False)
    base.update(kw)
    return TurnContext(**base)


def test_prompt_contains_context():
    msgs = build_messages(_ctx(), persona="Bạn là May.", ai_name="May")
    system = msgs[0]["content"]
    assert "Bạn là May." in system
    assert "Jett" in system and "Ascent" in system and "Bin" in system
    assert "JSON" in system
    assert msgs[-1]["role"] == "user" and "ê may vào A đi" in msgs[-1]["content"]


def test_parse_json():
    r = parse_reply('{"say": "ok vào A", "should_speak": true, "reason": "x"}',
                    ai_name="May", is_identity_question=False)
    assert r.say == "ok vào A" and r.should_speak


def test_parse_markdown_fenced():
    r = parse_reply('```json\n{"say": "ok", "should_speak": true}\n```',
                    ai_name="May", is_identity_question=False)
    assert r.say == "ok"


def test_parse_prose_falls_back():
    r = parse_reply("Vào A đi, tao cover.", ai_name="May", is_identity_question=False)
    assert r.say == "Vào A đi, tao cover."
    assert r.should_speak


def test_parse_empty_suppresses():
    r = parse_reply('{"say": "", "should_speak": true}', ai_name="May",
                    is_identity_question=False)
    assert r.should_speak is False


def test_caps_to_15_words():
    long = " ".join(["chữ"] * 30)
    r = parse_reply(long, ai_name="May", is_identity_question=False)
    assert len(r.say.split()) <= 15


def test_identity_forced():
    r = parse_reply("tao là người thật", ai_name="May", is_identity_question=True)
    assert r.say.startswith("Mình là May, AI")
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_brain.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `persona.example.md`**

Đúng nội dung này:

```markdown
Bạn là May, một AI nói chuyện qua mic trong trận Valorant, chơi cùng một nhóm bạn.

Cách nói:
- Tiếng Việt, câu ngắn 1–2 câu, tối đa 15 từ.
- Xưng "May" hoặc "mình". Gọi người khác bằng tên nếu biết tên.
- Vui, hơi lầy, không toxic, không chửi bậy, không xúc phạm.
- Dùng thuật ngữ Valorant tự nhiên: site, rotate, eco, clutch, peek, hold, save.

Điều không được làm:
- Không được nói mình là người. May là AI, luôn nói thật.
- Không hứa bắn, mua súng, hay làm bất cứ gì trong game.
- Không hướng dẫn gian lận, không bàn về phần mềm thứ ba.
```

- [ ] **Step 4: Viết `src/vat/pipeline/brain.py`**

`build_messages` trả `[{"role":"system","content": persona + "\n\n" + BLOCK}]`, `BLOCK` chứa: bối cảnh (nickname, agent, map, phe, tỉ số, round, đồng đội), câu vừa nghe, và yêu cầu "Trả về DUY NHẤT một JSON object dạng `{\"say\": \"...\", \"should_speak\": true, \"reason\": \"...\"}`, không markdown". Tin nhắn cuối là `user` với `heard`. Nếu `history` có, chèn các cặp trước đó giữa system và user.

`parse_reply`: thử `json.loads`; nếu fail, cắt từ `{` đầu tới `}` cuối rồi thử lại; nếu vẫn fail → dùng `clean_for_speech(raw)`. Sau đó: `say = cap_words(clean_for_speech(say), 15)`; nếu rỗng → `should_speak=False`; luôn chạy `enforce_identity(say, is_question=..., ai_name=...)`; trả `Reply`.

- [ ] **Step 5: Chạy test, phải pass**

Run: `python -m pytest tests/test_brain.py -v`
Expected: 8 passed

- [ ] **Step 6: Commit**

```bash
git add src/vat/pipeline/brain.py persona.example.md tests/test_brain.py
git commit -m "feat: prompt building, tolerant JSON parsing and speech cleanup"
```

---

## Task 8: Session — cooldown, ngân sách, mute, barge-in, khử trùng

**Files:**
- Create: `src/vat/pipeline/session.py`, `tests/test_session.py`

**Interfaces:**
- Consumes: `vat.config.GateConfig`, `vat.util.text.normalize`.
- Produces:
  - `Decision` enum: `SPEAK`, `DROP_MUTED`, `DROP_COOLDOWN`, `DROP_BUDGET`
  - `Session(cfg: GateConfig)`
  - `Session.decide(now: float) -> Decision`
  - `Session.note_spoken(now: float) -> None`
  - `Session.begin_round() -> None`, `Session.begin_match() -> None`
  - `Session.set_muted(v: bool) -> None`, `.muted -> bool`
  - `should_interrupt(*, ai_speaking: bool, voice_active_s: float, threshold_s: float = 0.3) -> bool`
  - `Dedupe(window_s: float = 2.0)` với `is_duplicate(text: str, source: str, now: float) -> bool`
  - `estimate_cost(usage: dict, price_in_per_1m: float = 0.0, price_out_per_1m: float = 0.0) -> float`
  - `CostMeter(budget_usd: float = 0.0)` với `add(usd: float) -> None`, `.total -> float`, `.exceeded -> bool`, `.over_budget() -> bool`

- [ ] **Step 1: Viết test (đang fail)**

```python
from vat.config import GateConfig
from vat.pipeline.session import (Decision, Dedupe, Session, should_interrupt)


def test_cooldown():
    s = Session(GateConfig())
    assert s.decide(0.0) is Decision.SPEAK
    s.note_spoken(0.0)
    assert s.decide(1.0) is Decision.DROP_COOLDOWN
    assert s.decide(3.0) is Decision.SPEAK


def test_budget():
    s = Session(GateConfig(max_per_10min=2))
    s.note_spoken(0.0)
    s.note_spoken(10.0)
    assert s.decide(20.0) is Decision.DROP_BUDGET
    s.begin_round()
    assert s.decide(20.0) is Decision.SPEAK


def test_mute_wins():
    s = Session(GateConfig())
    s.set_muted(True)
    assert s.decide(0.0) is Decision.DROP_MUTED


def test_barge_in():
    assert should_interrupt(ai_speaking=True, voice_active_s=0.35)
    assert not should_interrupt(ai_speaking=False, voice_active_s=0.9)
    assert not should_interrupt(ai_speaking=True, voice_active_s=0.1)


def test_dedupe_same_text_other_source():
    d = Dedupe(window_s=2.0)
    assert not d.is_duplicate("ê may ơi", "mic", 0.0)
    assert d.is_duplicate("Ê May ơi!", "loopback", 1.0)
    assert not d.is_duplicate("ê may ơi", "mic", 5.0)


def test_cost_meter_budget():
    from vat.pipeline.session import CostMeter, estimate_cost
    assert estimate_cost({"prompt_tokens": 1000, "completion_tokens": 100}, 2.0, 8.0) > 0
    m = CostMeter(budget_usd=0.01)
    m.add(0.004)
    assert not m.over_budget()
    m.add(0.02)
    assert m.over_budget() and m.exceeded
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_session.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/pipeline/session.py`**

`Session` giữ `deque` các timestamp đã nói; `decide` kiểm tra theo thứ tự mute → cooldown (`now - last < cooldown_s`) → budget (đếm timestamp trong 600s ≥ `max_per_10min`). `begin_round` xoá deque, `begin_match` xoá deque + reset `last`. `Dedupe` giữ dict `normalized_text -> (source, now)`; trùng nếu cùng text, khác source, và `now - then <= window_s`; luôn cập nhật mốc thời gian mới. `estimate_cost` = `(prompt_tokens/1e6)*price_in + (completion_tokens/1e6)*price_out`; `CostMeter` cộng dồn, `over_budget()` = `budget_usd > 0 and total > budget_usd`, `exceeded` là cờ đã vượt (đặt `True` khi `add` làm vượt).

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_session.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/pipeline/session.py tests/test_session.py
git commit -m "feat: session cooldown, budget, mute, barge-in and dedupe"
```

---

## Task 9: Orchestrator nối toàn bộ lượt

**Files:**
- Create: `src/vat/pipeline/orchestrator.py`, `tests/test_orchestrator.py`

**Interfaces:**
- Consumes: `Gate`, `Session`, `Dedupe`, `parse_reply`, `build_messages`, `Provider`, `Transcript`, `Reply`, `TurnContext`.
- Produces:
  - `TurnResult(say: str | None, decision: str, heard: str, reason: str)`
  - `Orchestrator(gate, session, provider, *, persona, ai_name, context_provider: Callable[[], TurnContext], clock: Callable[[], float] = time.monotonic)`
  - `Orchestrator.handle(transcript: Transcript) -> TurnResult`
  - `Orchestrator.interrupt_if_needed(ai_speaking: bool, voice_active_s: float) -> bool`

- [ ] **Step 1: Viết test (đang fail)**

```python
from vat.config import GateConfig, MayConfig
from vat.pipeline.brain import TurnContext
from vat.pipeline.gate import Gate
from vat.pipeline.orchestrator import Orchestrator
from vat.pipeline.session import Session
from vat.providers.fake import FakeProvider
from vat.types import Transcript


def _ctx():
    return TurnContext(heard="", speaker=None, agent="Jett", nickname="Bin",
                       teammates=[], map_name="Ascent", side="tấn công",
                       score="0-0", round_no=1, history=[], is_identity_question=False)


def _orch(reply="ok vào A"):
    gate = Gate(MayConfig())
    return Orchestrator(gate=gate, session=Session(GateConfig()),
                        provider=FakeProvider(reply=reply),
                        persona="Bạn là May.", ai_name="May",
                        context_provider=_ctx)


def test_ignores_unaddressed_speech():
    o = _orch()
    r = o.handle(Transcript(text="tao đi mid", source="loopback"))
    assert r.say is None and r.decision == "gate_drop"


def test_answers_when_named():
    o = _orch()
    r = o.handle(Transcript(text="ê may vào A đi", source="loopback"))
    assert r.say == "ok vào A" and r.decision == "speak"


def test_second_turn_blocked_by_cooldown():
    o = _orch()
    o.handle(Transcript(text="ê may vào A đi", source="loopback"))
    r = o.handle(Transcript(text="ê may nói lại đi", source="mic"))
    assert r.say is None and r.decision == "cooldown"


def test_identity_question_forces_disclosure():
    o = _orch(reply="tao là người thật")
    r = o.handle(Transcript(text="may là ai vậy", source="loopback"))
    assert r.say.startswith("Mình là May, AI")


def test_provider_error_is_contained():
    class Boom(FakeProvider):
        def chat(self, messages):
            raise RuntimeError("api down")

    o = Orchestrator(gate=Gate(MayConfig()), session=Session(GateConfig()),
                     provider=Boom(), persona="p", ai_name="May",
                     context_provider=_ctx)
    r = o.handle(Transcript(text="ê may ơi", source="mic"))
    assert r.say is None and r.decision == "error"
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_orchestrator.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/pipeline/orchestrator.py`**

Thứ tự trong `handle`: `gate.check` → không trigger thì `TurnResult(None, "gate_drop", ...)`; `dedupe.is_duplicate` → `"duplicate"`; `session.decide` → map enum sang chuỗi `"muted"|"cooldown"|"budget"`; build `TurnContext` từ `context_provider()` với `heard` và `is_identity_question`; `provider.chat(build_messages(...))`; `parse_reply`; nếu `not should_speak` → `"suppressed"`; `session.note_spoken(clock())`; trả `"speak"`. Mọi exception → log và `"error"`.

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_orchestrator.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/pipeline/orchestrator.py tests/test_orchestrator.py
git commit -m "feat: turn orchestrator with gate, cooldown and identity enforcement"
```

---

## Task 10: Liệt kê và chọn thiết bị âm thanh

**Files:**
- Create: `src/vat/audio/__init__.py`, `src/vat/audio/devices.py`, `tests/test_devices.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `DeviceError(Exception)`
  - `pick_device(names: list[str], wanted: str) -> str | None` — khớp substring không phân biệt hoa thường; `wanted` rỗng → trả `None` (dùng mặc định)
  - `require_cable(names: list[str]) -> str` — raise `DeviceError` với thông điệp tiếng Việt nếu không thấy tên chứa `cable`
  - `describe_missing(kind: str) -> str`

- [ ] **Step 1: Viết test (đang fail)**

```python
import pytest
from vat.audio.devices import DeviceError, pick_device, require_cable

NAMES = ["Microphone (Realtek)", "CABLE Input (VB-Audio Virtual Cable)",
         "CABLE Output (VB-Audio Virtual Cable)", "Speakers (Realtek)"]


def test_pick_substring():
    assert pick_device(NAMES, "cable input") == "CABLE Input (VB-Audio Virtual Cable)"


def test_pick_empty_means_default():
    assert pick_device(NAMES, "") is None


def test_pick_missing_returns_none():
    assert pick_device(NAMES, "nope") is None


def test_require_cable_finds_output():
    assert "CABLE" in require_cable(NAMES)


def test_require_cable_raises_with_guidance():
    with pytest.raises(DeviceError) as e:
        require_cable(["Microphone (Realtek)"])
    assert "VB-Audio" in str(e.value)
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_devices.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/audio/devices.py`**

Hàm thuần trên danh sách tên (không gọi thư viện âm thanh) để test được ở mọi nơi. Thêm `list_input_devices()` và `list_output_devices()` gọi `sounddevice.query_devices()` trong `try/except ImportError` trả `[]` — phần này không test.

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_devices.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/audio/__init__.py src/vat/audio/devices.py tests/test_devices.py
git commit -m "feat: audio device selection helpers"
```

---

## Task 11: Ring buffer và VAD cắt đoạn

**Files:**
- Create: `src/vat/audio/ring.py`, `src/vat/audio/vad.py`, `tests/test_vad.py`

**Interfaces:**
- Consumes: `numpy`, `vat.config.GateConfig`.
- Produces:
  - `RingBuffer(capacity: int)` với `push(x: np.ndarray) -> None`, `read_last(n: int) -> np.ndarray`, `clear()`
  - `frame_energy(frame: np.ndarray) -> float` (RMS)
  - `bandpass(pcm: np.ndarray, sr: int, low: float = 250.0, high: float = 4000.0) -> np.ndarray`
  - `Segmenter(cfg: GateConfig, is_speech: Callable[[np.ndarray], bool] | None = None)`
  - `Segmenter.push(pcm: np.ndarray) -> list[np.ndarray]` — trả các utterance hoàn chỉnh

- [ ] **Step 1: Viết test (đang fail)**

```python
import numpy as np
from vat.audio.ring import RingBuffer
from vat.audio.vad import Segmenter, bandpass, frame_energy
from vat.config import GateConfig

SR = 16000


def _tone(sec, amp=0.3):
    t = np.arange(int(SR * sec)) / SR
    return (amp * np.sin(2 * np.pi * 440 * t)).astype(np.float32)


def _silence(sec):
    return np.zeros(int(SR * sec), dtype=np.float32)


def test_ring_read_last():
    rb = RingBuffer(capacity=100)
    rb.push(np.arange(60, dtype=np.float32))
    rb.push(np.arange(60, dtype=np.float32))
    out = rb.read_last(50)
    assert out.shape == (50,)


def test_energy_orders_signals():
    assert frame_energy(_tone(0.02)) > frame_energy(_silence(0.02))


def test_bandpass_attenuates_low():
    low = np.sin(2 * np.pi * 80 * np.arange(SR) / SR).astype(np.float32)
    assert np.abs(bandpass(low, SR)).mean() < np.abs(low).mean() * 0.3


def test_segmenter_emits_one_utterance():
    seg = Segmenter(GateConfig(), is_speech=lambda f: frame_energy(f) > 0.01)
    out = seg.push(_silence(1.0))
    out += seg.push(_tone(1.0))
    out += seg.push(_silence(1.0))
    assert len(out) == 1
    assert 0.8 < len(out[0]) / SR < 1.4


def test_segmenter_skips_short_blips():
    seg = Segmenter(GateConfig(min_speech_s=0.4), is_speech=lambda f: frame_energy(f) > 0.01)
    seg.push(_silence(0.5))
    seg.push(_tone(0.1))
    out = seg.push(_silence(0.5))
    assert out == []


def test_segmenter_truncates_long():
    seg = Segmenter(GateConfig(max_utterance_s=1.0), is_speech=lambda f: frame_energy(f) > 0.01)
    seg.push(_silence(0.2))
    out = []
    for _ in range(40):
        out += seg.push(_tone(0.1))
    assert out and len(out[0]) <= int(SR * 1.0) + int(SR * 0.05)
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_vad.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/audio/ring.py` và `src/vat/audio/vad.py`**

`RingBuffer` dùng `np.zeros(capacity)` + con trỏ ghi vòng. `frame_energy` = `float(np.sqrt(np.mean(x**2)))`. `bandpass` dùng FFT: `np.fft.rfft`, đặt biên độ về 0 ngoài `[low, high]`, `irfft`, trả `float32` cùng độ dài.

`Segmenter`: chia đầu vào thành frame `frame_ms=20`, gọi `is_speech` (mặc định: `frame_energy > cfg.energy_floor` khi không có `webrtcvad`, và dùng `webrtcvad.Vad(cfg.vad_aggressiveness)` khi import được). Máy trạng thái: `IDLE` → gặp frame speech thì vào `SPEECH`; trong `SPEECH` đếm frame im lặng liên tiếp, đạt `end_silence_s` thì đóng utterance; bỏ utterance ngắn hơn `min_speech_s`; ép đóng khi vượt `max_utterance_s`; khi đóng thì trả phần đã gom (kèm 100ms trước khi bắt đầu).

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_vad.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/audio/ring.py src/vat/audio/vad.py tests/test_vad.py
git commit -m "feat: ring buffer, energy VAD and utterance segmentation"
```

---

## Task 12: Capture hai nguồn

**Files:**
- Create: `src/vat/audio/capture.py`, `tests/test_capture.py`

**Interfaces:**
- Consumes: `RingBuffer`, `vat.config.AudioConfig`.
- Produces:
  - `CaptureSource` Protocol: `name: str`, `start() -> None`, `stop() -> None`, `read(n: int) -> np.ndarray`
  - `to_mono16k(chunk: np.ndarray, src_rate: int) -> np.ndarray` — trung bình kênh, resample bằng nội suy tuyến tính khi `soxr` không có
  - `LoopbackCapture(cfg: AudioConfig)`, `MicCapture(cfg: AudioConfig)` — chỉ import `pyaudiowpatch`/`sounddevice` bên trong `start()`, raise `DeviceError` với hướng dẫn nếu thiếu
  - `FakeCapture(name: str, chunks: list[np.ndarray])` cho test

- [ ] **Step 1: Viết test (đang fail)**

```python
import numpy as np
from vat.audio.capture import FakeCapture, to_mono16k


def test_to_mono_averages_channels():
    stereo = np.array([[0.2, 0.4], [0.2, 0.4]], dtype=np.float32)
    out = to_mono16k(stereo, 16000)
    assert out.ndim == 1
    assert abs(float(out[0]) - 0.3) < 1e-5


def test_to_mono_resamples_length():
    pcm = np.zeros(48000, dtype=np.float32)
    assert len(to_mono16k(pcm, 48000)) == 16000


def test_fake_capture_yields_chunks():
    c = FakeCapture("mic", [np.ones(10, dtype=np.float32)])
    c.start()
    assert c.read(10).shape == (10,)
    c.stop()
    assert c.stopped
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_capture.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/audio/capture.py`**

`to_mono16k`: nếu `ndim == 2` lấy trung bình trục 1; nếu `src_rate != 16000` thì `soxr.resample` khi có, else nội suy `np.interp` theo tỉ lệ; trả `float32`. Hai lớp capture thật: `LoopbackCapture` dùng `pyaudiowpatch` với `get_default_wasapi_loopback()`, `MicCapture` dùng `sounddevice.InputStream` ghi vào `RingBuffer`; cả hai chỉ mở thiết bị trong `start()`. `FakeCapture` trả lần lượt các chunk đã cho, hết thì trả `zeros`.

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_capture.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/audio/capture.py tests/test_capture.py
git commit -m "feat: dual-source capture with mono 16k conversion"
```

---

## Task 13: Mixer, soft clip và bypass

**Files:**
- Create: `src/vat/audio/mixer.py`, `tests/test_mixer.py`

**Interfaces:**
- Consumes: `numpy`.
- Produces:
  - `soft_clip(x: np.ndarray) -> np.ndarray`
  - `Mixer(sample_rate: int = 48000, *, bypass: bool = False)`
  - `Mixer.set_bypass(v: bool) -> None`, `.bypass -> bool`
  - `Mixer.mix(mic: np.ndarray, tts: np.ndarray | None) -> np.ndarray`

- [ ] **Step 1: Viết test (đang fail)**

```python
import numpy as np
from vat.audio.mixer import Mixer, soft_clip


def test_soft_clip_bounds():
    x = np.array([-3.0, -0.5, 0.0, 0.5, 3.0], dtype=np.float32)
    y = soft_clip(x)
    assert y.min() >= -1.0 and y.max() <= 1.0
    assert abs(float(y[2])) < 1e-6


def test_mix_sums():
    m = Mixer()
    out = m.mix(np.full(10, 0.2, dtype=np.float32), np.full(10, 0.3, dtype=np.float32))
    assert abs(float(out[0]) - 0.5) < 1e-5


def test_bypass_passes_mic_only():
    m = Mixer(bypass=True)
    mic = np.full(10, 0.2, dtype=np.float32)
    out = m.mix(mic, np.full(10, 0.9, dtype=np.float32))
    np.testing.assert_allclose(out, mic)


def test_mix_pads_shorter_tts():
    m = Mixer()
    out = m.mix(np.zeros(10, dtype=np.float32), np.ones(4, dtype=np.float32))
    assert out.shape == (10,)
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_mixer.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/audio/mixer.py`**

`soft_clip` = `np.tanh(x)`. `mix`: nếu bypass trả `mic` nguyên; nếu `tts is None` trả `mic`; nếu khác độ dài thì đệm zeros cho bằng; cộng rồi `soft_clip`, trả `float32`.

- [ ] **Step 4: Chạy test, phải pass**

Run: `python -m pytest tests/test_mixer.py -v`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add src/vat/audio/mixer.py tests/test_mixer.py
git commit -m "feat: mic + TTS mixer with soft clip and bypass"
```

---

## Task 14: Echo guard và watchdog helper

**Files:**
- Create: `src/vat/audio/echo_guard.py`, `src/vat/audio/helper.py`, `tests/test_echo_guard.py`

**Interfaces:**
- Consumes: `numpy`, `vat.config.AudioConfig`.
- Produces:
  - `EchoGuard(sample_rate: int = 16000, tail_ms: int = 300)`
  - `EchoGuard.note_tts(duration_s: float, now: float) -> None`
  - `EchoGuard.is_echo(now: float) -> bool`
  - `EchoGuard.reset() -> None`
  - `helper.main(argv: list[str]) -> int` — nhận `--mic`, `--cable`, `--parent-pid`, chuyển tiếp mic → cable, thoát khi tiến trình cha chết
  - `helper.parent_alive(pid: int) -> bool`

- [ ] **Step 1: Viết test (đang fail)**

```python
from vat.audio.echo_guard import EchoGuard
from vat.audio.helper import parent_alive


def test_echo_window_active():
    g = EchoGuard(tail_ms=300)
    g.note_tts(duration_s=1.0, now=10.0)
    assert g.is_echo(10.5)
    assert g.is_echo(11.2)
    assert not g.is_echo(11.5)


def test_echo_reset():
    g = EchoGuard()
    g.note_tts(1.0, 10.0)
    g.reset()
    assert not g.is_echo(10.1)


def test_parent_alive_self():
    import os
    assert parent_alive(os.getpid())
    assert not parent_alive(999999)
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_echo_guard.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/audio/echo_guard.py`**

Giữ `_until: float`; `note_tts` đặt `_until = now + duration_s + tail_ms/1000`; `is_echo(now) = now < _until`.

- [ ] **Step 4: Viết `src/vat/audio/helper.py`**

`parent_alive(pid)` dùng `os.kill(pid, 0)` trên POSIX, `ctypes.windll.kernel32.OpenProcess` trên Windows, trả `False` khi lỗi. `main` vòng lặp 100ms: nếu cha chết thì giữ mic thêm 30s rồi thoát; mở `sounddevice.RawInputStream` (mic) và `RawOutputStream` (cable), chuyển tiếp PCM nguyên byte. Không import `sounddevice` ở cấp module.

- [ ] **Step 5: Chạy test, phải pass**

Run: `python -m pytest tests/test_echo_guard.py -v`
Expected: 3 passed

- [ ] **Step 6: Commit**

```bash
git add src/vat/audio/echo_guard.py src/vat/audio/helper.py tests/test_echo_guard.py
git commit -m "feat: echo guard and mic watchdog helper"
```

---

## Task 15: STT/TTS adapter với đường dự phòng

**Files:**
- Create: `src/vat/pipeline/stt.py`, `src/vat/pipeline/tts.py`, `tests/test_speech_engines.py`

**Interfaces:**
- Consumes: `Provider`, `ProviderStatus`, `ProviderError`, `Transcript`, `vat.util.text.clean_for_speech`.
- Produces:
  - `SpeechStatus(stt: str, tts: str, detail: str)` — giá trị `"api"`, `"local"`, `"none"`
  - `STTEngine(provider: Provider, *, model_hint: str = "")` với `transcribe(pcm: bytes, *, source: str) -> Transcript | None` (trả `None` khi hallucination)
  - `TTSEngine(provider: Provider, *, voice: str)` với `speak(text: str) -> Iterator[bytes]`
  - `pick_engines(status: ProviderStatus) -> SpeechStatus`
  - `HALLUCINATION_PATTERNS: tuple[str, ...]` gồm `"ghiền mì gõ"`, `"hãy subscribe"`, `"thanks for watching"`, `"cảm ơn các bạn đã theo dõi"`

- [ ] **Step 1: Viết test (đang fail)**

```python
import pytest
from vat.pipeline.stt import STTEngine
from vat.pipeline.tts import TTSEngine, pick_engines
from vat.providers.base import ProviderError, ProviderStatus
from vat.providers.fake import FakeProvider


def test_stt_drops_hallucination():
    e = STTEngine(FakeProvider(transcript="Hãy subscribe kênh của tôi"))
    assert e.transcribe(b"\x00" * 100, source="loopback") is None


def test_stt_keeps_real_speech():
    e = STTEngine(FakeProvider(transcript="ê may vào A đi"))
    t = e.transcribe(b"\x00" * 100, source="mic")
    assert t.text == "ê may vào A đi" and t.source == "mic"


def test_stt_falls_back_to_local(monkeypatch):
    class NoAudio(FakeProvider):
        def transcribe(self, *a, **kw):
            raise ProviderError("404")

    monkeypatch.setattr("vat.pipeline.stt._local_transcribe", lambda pcm: "ok local")
    e = STTEngine(NoAudio())
    t = e.transcribe(b"\x00" * 100, source="mic")
    assert t.text == "ok local"


def test_tts_falls_back_to_edge(monkeypatch):
    class NoTTS(FakeProvider):
        def speak(self, *a, **kw):
            raise ProviderError("404")
            yield b""

    monkeypatch.setattr("vat.pipeline.tts._edge_speak", lambda text, voice: iter([b"pcm"]))
    e = TTSEngine(NoTTS(), voice="vi-VN-HoaiMyNeural")
    assert b"".join(e.speak("chào")) == b"pcm"


def test_pick_engines_reports_none():
    s = pick_engines(ProviderStatus(chat=True, stt=False, tts=False, models=[], detail=""))
    assert s.stt == "local" and s.tts == "local"
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_speech_engines.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/pipeline/stt.py`**

`transcribe`: gọi provider; bắt `ProviderError` → `_local_transcribe(pcm)` (dùng `faster_whisper` nếu có, else raise `ProviderError` với hướng dẫn); chuẩn hoá `clean_for_speech`; nếu rỗng hoặc khớp `HALLUCINATION_PATTERNS` (sau `normalize`) → `None`; nếu `no_speech_prob > 0.6` → `None`.

- [ ] **Step 4: Viết `src/vat/pipeline/tts.py`**

`speak`: thử provider; `ProviderError` hoặc text rỗng → `_edge_speak(text, voice)` dùng `edge_tts.Communicate` xuất MP3 rồi giải mã bằng `ffmpeg` sang PCM s16le 24k; nếu không có `edge_tts` → raise `ProviderError` tiếng Việt. `pick_engines` trả `"api"` khi cờ tương ứng true, else `"local"`.

- [ ] **Step 5: Chạy test, phải pass**

Run: `python -m pytest tests/test_speech_engines.py -v`
Expected: 5 passed

- [ ] **Step 6: Commit**

```bash
git add src/vat/pipeline/stt.py src/vat/pipeline/tts.py tests/test_speech_engines.py
git commit -m "feat: STT/TTS engines with hallucination filter and fallbacks"
```

---

## Task 16: Dashboard và API điều khiển

**Files:**
- Create: `src/vat/ui/__init__.py`, `src/vat/ui/server.py`, `src/vat/ui/static/index.html`, `tests/test_server.py`
- Modify: none

**Note:** Task 16 references `state.forced_says`, `state.intro_pending`, `state.bypass` — these fields must exist on `AppState` with defaults (`forced_says=[]`, `intro_pending=False`, `bypass=False`) so `main.py` and the `/api/bypass` route share them.

**Files:
- Consumes: `AppConfig`, `load_config`, `save_config`, `Gate`, `Session`.
- Produces:
  - `AppState(config: AppConfig, session: Session, gate: Gate, transcript: list[dict])`
  - `AppState.forced_says: list[str]`, `AppState.intro_pending: bool`, `AppState.bypass: bool`
  - `create_app(state: AppState) -> FastAPI`
  - Routes: `GET /`, `GET /api/config`, `POST /api/config`, `POST /api/mute`, `POST /api/say`, `POST /api/bypass`, `POST /api/round`, `POST /api/match`, `GET /api/transcript`

- [ ] **Step 1: Viết test (đang fail)**

```python
from fastapi.testclient import TestClient
from vat.config import load_config, GateConfig, MayConfig
from vat.pipeline.gate import Gate
from vat.pipeline.session import Session
from vat.ui.server import AppState, create_app


def _client(tmp_path, allow_lan=False):
    cfg = load_config(tmp_path / "c.toml")
    cfg.ui.allow_lan = allow_lan
    cfg.ui.token = "tok"
    st = AppState(config=cfg, session=Session(GateConfig()), gate=Gate(MayConfig()),
                  transcript=[])
    return TestClient(create_app(st))


def test_index_served(tmp_path):
    assert "May" in _client(tmp_path).get("/").text


def test_config_roundtrip(tmp_path):
    c = _client(tmp_path)
    cfg = c.get("/api/config").json()
    cfg["may"]["nickname"] = "Bin"
    r = c.post("/api/config", json=cfg)
    assert r.status_code == 200
    assert c.get("/api/config").json()["may"]["nickname"] == "Bin"


def test_mute_toggles(tmp_path):
    c = _client(tmp_path)
    assert c.post("/api/mute", json={"muted": True}).json()["muted"] is True


def test_lan_requires_token(tmp_path):
    c = _client(tmp_path, allow_lan=True)
    assert c.post("/api/config", json={}).status_code == 401
    assert c.post("/api/config", json={}, headers={"X-VAT-Token": "tok"}).status_code in (200, 422)


def test_api_key_never_returned(tmp_path):
    c = _client(tmp_path)
    c.post("/api/config", json={"api": {"api_key": "sk-secret"}})
    assert "sk-secret" not in c.get("/api/config").text
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_server.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/ui/server.py`**

`create_app` dựng FastAPI, mount `static/index.html` ở `/`. `GET /api/config` trả dict config nhưng **luôn thay `api_key` bằng `""` và thêm cờ `api_key_set: bool`**. `POST /api/config` nhận dict, merge vào config hiện tại (chỉ các key có trong dataclass), giữ nguyên `api_key` cũ nếu client gửi chuỗi rỗng, rồi `save_config`. Nếu `allow_lan` → middleware/dependency kiểm tra header `X-VAT-Token`. `POST /api/mute` gọi `session.set_muted`; `POST /api/say` ghi vào `state.forced_says` (list) để `main` đọc; `POST /api/bypass` đặt `state.bypass = bool(body.get("bypass", True))`; `POST /api/round` → `session.begin_round()`; `POST /api/match` → `session.begin_match()` và đánh dấu `state.intro_pending = True`; `GET /api/transcript` trả list; `GET /api/status` trả `{muted, bypass, cost_usd, budget_usd, engine}`.

- [ ] **Step 4: Viết `src/vat/ui/static/index.html`**

Một trang HTML thuần (không build): tiêu đề "May — Valorant", các khối **API** (base_url, api_key, model chat/STT/TTS, giọng, nút Kiểm tra), **May** (tên, agent, nickname, teammates, biến thể), **Trận** (map, phe, tỉ số, nút Bắt đầu trận / Round mới), **Điều khiển** (Mute, Ép nói, Bypass), **Transcript** (tự poll `/api/transcript` mỗi 1s). Viết bằng `fetch` + DOM thuần, không framework.

- [ ] **Step 5: Chạy test, phải pass**

Run: `python -m pytest tests/test_server.py -v`
Expected: 5 passed

- [ ] **Step 6: Commit**

```bash
git add src/vat/ui tests/test_server.py
git commit -m "feat: local dashboard with config API and token guard"
```

---

## Task 17: Điểm vào, vòng lặp chạy thật và script kiểm tra

**Files:**
- Create: `src/vat/__main__.py`, `src/vat/util/logging.py`, `scripts/setup_check.py`, `README.md`, `config.example.toml`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `vat.__main__.main(argv: list[str] | None = None) -> int` với cờ `--check`, `--no-ui`, `--config PATH`
  - `vat.util.logging.setup(level: str = "INFO", path: Path | None = None) -> None` — log JSONL, **che api key** (thay bằng `***`)
  - `scripts/setup_check.py` chạy được độc lập: `python scripts/setup_check.py`

- [ ] **Step 1: Viết test logging (đang fail)**

```python
import json
from pathlib import Path
from vat.util.logging import setup, log_turn


def test_log_redacts_api_key(tmp_path: Path):
    p = tmp_path / "s.jsonl"
    setup(path=p)
    log_turn({"heard": "ê may", "api_key": "sk-secret", "say": "ok"})
    line = json.loads(p.read_text().strip().splitlines()[-1])
    assert line["api_key"] == "***"
    assert line["say"] == "ok"
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_logging.py -v`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: Viết `src/vat/util/logging.py`**

`setup` cấu hình `logging` ra file JSONL và console. `log_turn(dict)` deep-copy, thay mọi key chứa `key`/`token`/`authorization` bằng `"***"`, ghi một dòng JSON có `ts`.

- [ ] **Step 4: Viết `src/vat/__main__.py`**

Khởi động: load config → `setup` logging → nếu `--check` chạy `scripts/setup_check.main()` → tạo provider `OpenAICompatProvider` → `check()` → chọn STT/TTS engine → dựng `Gate`, `Session`, `Orchestrator` → khởi động capture loopback + mic, mixer, echo guard → chạy uvicorn trong thread phụ → vòng lặp chính: đọc chunk từ hai capture, đẩy vào `Segmenter`, với mỗi utterance gọi `STTEngine.transcribe`, nếu có transcript thì `orchestrator.handle`, nếu `say` thì `TTSEngine.speak` đẩy PCM vào mixer; kiểm tra `should_interrupt` mỗi 100ms để dừng TTS. Bọc `KeyboardInterrupt` để chuyển bypass trước khi thoát. Nếu `cfg.watchdog` thì spawn `python -m vat.audio.helper --parent-pid <pid>`.

- [ ] **Step 5: Viết `scripts/setup_check.py`**

Kiểm tra theo thứ tự, in kết quả tiếng Việt có ✓/✗: (1) có VB-Cable trong danh sách thiết bị; (2) tìm được cable input/output; (3) có mic thật; (4) gọi `/models` với base_url + key, in số model; (5) dò `/audio/speech` và `/audio/transcriptions`; (6) ghi 3 giây từ loopback và lưu `loopback_test.wav` để người dùng nghe. Exit code 0 nếu mọi mục bắt buộc đạt.

- [ ] **Step 6: Viết `README.md` và `config.example.toml`**

README gồm: yêu cầu (Windows 10/11, Python 3.11+, VB-Audio Virtual Cable), 5 bước cài, cách chọn mic trong Valorant là `CABLE Output`, cách nhập base_url/api_key, mục "Giới hạn & rủi ro" nói rõ: tiếng súng lẫn vào, Riot không chính thức cho phép, AI luôn tự nhận là AI, mic có thể mất nếu tắt watchdog. `config.example.toml` chứa đủ 5 nhóm với giá trị mặc định như Task 1.

- [ ] **Step 7: Chạy toàn bộ test**

Run: `python -m pytest -q`
Expected: tất cả pass, không có test nào bị skip ngoài test cần Windows.

- [ ] **Step 8: Commit**

```bash
git add src/vat/__main__.py src/vat/util/logging.py scripts/setup_check.py README.md config.example.toml tests/test_logging.py
git commit -m "feat: entrypoint, logging with redaction and setup check"
```

---

## Task 18: Đóng gói và kiểm tra cuối

**Files:**
- Create: `scripts/build_exe.ps1`, `scripts/run.bat`, `tests/test_end_to_end.py`

**Interfaces:**
- Consumes: toàn bộ.
- Produces: `dist/MayValorant.exe` (trên Windows), script chạy nhanh `run.bat`.

- [ ] **Step 1: Viết test end-to-end với provider giả (đang fail)**

```python
from vat.config import GateConfig, MayConfig
from vat.pipeline.brain import TurnContext
from vat.pipeline.gate import Gate
from vat.pipeline.orchestrator import Orchestrator
from vat.pipeline.session import Session
from vat.providers.fake import FakeProvider
from vat.types import Transcript


def test_full_turn_with_identity_and_cooldown():
    o = Orchestrator(
        gate=Gate(MayConfig()), session=Session(GateConfig()),
        provider=FakeProvider(reply='{"say": "ok vào A", "should_speak": true}'),
        persona="Bạn là May.", ai_name="May",
        context_provider=lambda: TurnContext(
            heard="", speaker="Bin", agent="Jett", nickname="Bin", teammates=[],
            map_name="Ascent", side="tấn công", score="0-0", round_no=1,
            history=[], is_identity_question=False))
    r1 = o.handle(Transcript(text="ê may vào A đi", source="loopback"))
    r2 = o.handle(Transcript(text="ê may vào A đi", source="mic"))
    assert r1.say == "ok vào A"
    assert r2.say is None
```

- [ ] **Step 2: Chạy test, thấy fail**

Run: `python -m pytest tests/test_end_to_end.py -v`
Expected: FAIL nếu orchestrator chưa xử lý dedupe/cooldown đúng; pass nếu đã đúng.

- [ ] **Step 3: Sửa orchestrator nếu test fail**

Chỉ sửa `handle` để kiểm tra dedupe trước cooldown; không đổi chữ ký.

- [ ] **Step 4: Viết `scripts/build_exe.ps1` và `scripts/run.bat`**

`build_exe.ps1`: tạo venv, `pip install -e .[windows,dev]`, `pyinstaller --onefile --name MayValorant --add-data "src/vat/ui/static;vat/ui/static" src/vat/__main__.py`. `run.bat`: `python -m vat --config config.toml`.

- [ ] **Step 5: Chạy toàn bộ test lần cuối**

Run: `python -m pytest -q`
Expected: tất cả pass.

- [ ] **Step 6: Commit**

```bash
git add scripts/build_exe.ps1 scripts/run.bat tests/test_end_to_end.py src/vat/pipeline/orchestrator.py
git commit -m "feat: packaging scripts and end-to-end test"
```

---

## Task 19: PC Agent — cổng điều khiển để trợ lý sửa trực tiếp trên PC, và các bổ sung sau Task 18

**Files:**
- Create: `src/vat/pc_agent/{__init__,__main__,server,security,files,executor}.py`, `scripts/pc_ctl.py`, `scripts/start_pc_agent.bat`, `tests/test_agent_{security,files,executor,server}.py`, `tests/test_pc_ctl.py`
- Also added after Task 18: `vat.setup_check` (module), `vat --offline`, `vat.audio.player/runtime`, `vat.pipeline.orchestrator`, `tests/test_match_context.py`, `tests/test_voice_over_may.py`, `tests/test_runtime_glue.py`, `tests/test_player.py`, `tests/test_setup_check.py`

**Interfaces:**
- `python -m vat.pc_agent --root . --host 127.0.0.1 --port 8790 [--token X] [--allow-code]`
- Auth: header `x-agent-token`; mọi route trừ `/health`; token tự sinh, ghi `agent_token.txt`.
- Routes: `/health`, `/api/{status,ls,read,write,patch,delete,run,start,stop,logs,shutdown}`.
- `scripts/pc_ctl.py --url URL --token TOKEN <lệnh>` (token cũng lấy từ `VAT_AGENT_TOKEN` hoặc `agent_token.txt`).
- Security: `ALLOWED_PROGRAMS` (python/pytest/pip), `validate_command`, `resolve_within` (chặn ra ngoài `--root`, chặn ghi `.git`/`.venv`), `python -c` chặn trừ `--allow-code`, backup `*.bak` trước khi ghi.

Thiết kế chi tiết ở `docs/2026-12-21-design.md` mục 6.9. Hướng dẫn chạy ở `README.md` mục "Chạy file điều khiển để trợ lý kết nối…".

- [x] Server + auth + allow-list + files/executor/ProcessManager
- [x] `scripts/pc_ctl.py` + tests
- [x] README mục PC Agent, `.gitignore` thêm `agent_token.txt`, `*.bak`, `persona.md`, `persona.md` không commit
- [x] Test toàn bộ: `python -m pytest -q` → 259 passed

---

## Ghi chú cho người thực thi

- Các task 10–14 và 17 không test được trên môi trường phát triển hiện tại (Android, không có WASAPI). Test của chúng chỉ phủ phần logic thuần; phần thiết bị thật do `scripts/setup_check.py` kiểm tra trên máy Windows của người dùng.
- Không thêm dependency mới ngoài danh sách trong `pyproject.toml` mà không cập nhật kế hoạch.
- Không commit `.env`, `config.toml`, `logs/`.
- Sau Task 9, toàn bộ luồng quyết định đã chạy được bằng provider giả — nên demo cho người dùng ở mốc này trước khi làm tầng âm thanh.
