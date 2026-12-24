"""Bộ nhớ dài hạn cục bộ: lọc bí mật, giới hạn, học từ hội thoại, dashboard."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from vat.config import AppConfig, GateConfig, MayConfig, load_config
from vat.memory import (
    DEFAULT_MAX_NOTES,
    MAX_NOTE_CHARS,
    MemoryRejected,
    MemoryStore,
    build_learning_messages,
    clean_note_text,
    clone_learning_provider,
    learn_from_exchange,
    normalize_kind,
    parse_learning_reply,
)
from vat.pipeline.brain import TurnContext
from vat.pipeline.gate import Gate
from vat.pipeline.orchestrator import Orchestrator
from vat.pipeline.session import Session
from vat.providers.fake import FakeProvider
from vat.types import Transcript
from vat.ui.server import AppState, create_app


# --- clean_note_text / normalize_kind -------------------------------------


def test_clean_note_text_accepts_vietnamese_and_collapses_whitespace():
    assert clean_note_text("  - Bin   thích\n gọi May là em  ") == "Bin thích gọi May là em"


@pytest.mark.parametrize("bad", ["", "  ", "ab", None, 123, "\x00\x01"])
def test_clean_note_text_rejects_empty_or_too_short(bad):
    with pytest.raises(MemoryRejected):
        clean_note_text(bad)


@pytest.mark.parametrize(
    "secret",
    [
        "API key sk-abcdef1234567890",
        "Dùng api_key: supersecretvalue",
        "token=abcdefghijkl",
        "mật khẩu: 12345678",
        "password=hunter2",
        "Bearer abcdefghijklmnop",
        "data:image/png;base64,AAAA",
        "chuỗi " + "a" * 40,
    ],
)
def test_clean_note_text_rejects_secrets_and_images(secret):
    with pytest.raises(MemoryRejected):
        clean_note_text(secret)


def test_clean_note_text_clips_long_notes():
    text = "Bin thích câu trả lời ngắn gọn " + "từ " * 200
    clean = clean_note_text(text)
    assert len(clean) == MAX_NOTE_CHARS
    assert clean.endswith("…")


def test_normalize_kind_falls_back_to_fact():
    assert normalize_kind("preference") == "preference"
    assert normalize_kind(" STYLE ") == "style"
    assert normalize_kind("hack") == "fact"
    assert normalize_kind(None) == "fact"


# --- MemoryStore -----------------------------------------------------------


def test_store_add_dedupe_update_delete_clear_and_persist(tmp_path):
    path = tmp_path / "memory.json"
    store = MemoryStore(path)
    assert store.notes() == []
    assert store.prompt_text() == ""

    first = store.add("Bin thích gọi May là em", kind="preference")
    assert first["source"] == "manual" and first["kind"] == "preference"
    assert first["created_at"]
    assert len(first["id"]) >= 8
    # Trùng nội dung (khác hoa/thường/khoảng trắng) không thêm mới.
    assert store.add("  bin thích gọi may là em ")["id"] == first["id"]
    second = store.add("Khoa hay chơi Jett", kind="player", source="auto")
    assert len(store.notes()) == 2

    # Nạp lại từ đĩa.
    reloaded = MemoryStore(path)
    assert [n["text"] for n in reloaded.notes()] == [
        "Bin thích gọi May là em",
        "Khoa hay chơi Jett",
    ]
    assert reloaded.notes()[1]["source"] == "auto"

    updated = store.update(second["id"], "Khoa thích chơi Jett", kind="style")
    assert updated and updated["text"] == "Khoa thích chơi Jett"
    assert updated["kind"] == "style"
    assert store.update("missing", "không có") is None
    assert store.update("", "không có") is None

    assert store.delete(first["id"]) is True
    assert store.delete(first["id"]) is False
    assert store.delete("") is False
    assert [n["text"] for n in store.notes()] == ["Khoa thích chơi Jett"]

    assert store.clear() == 1
    assert store.notes() == []
    assert store.clear() == 0
    assert json.loads(path.read_text(encoding="utf-8"))["notes"] == []
    assert not path.with_name("memory.json.tmp").exists()


def test_store_add_rejects_secret_without_writing(tmp_path):
    path = tmp_path / "memory.json"
    store = MemoryStore(path)
    with pytest.raises(MemoryRejected):
        store.add("api_key: sk-abcdef1234567890")
    assert store.notes() == []
    assert not path.exists()


def test_store_update_rejects_secret_and_keeps_old(tmp_path):
    store = MemoryStore(tmp_path / "memory.json")
    note = store.add("Bin thích câu ngắn")
    with pytest.raises(MemoryRejected):
        store.update(note["id"], "mật khẩu: 12345678")
    assert store.notes()[0]["text"] == "Bin thích câu ngắn"


def test_store_max_notes_trims_oldest(tmp_path):
    store = MemoryStore(tmp_path / "memory.json", max_notes=5)
    for i in range(8):
        store.add(f"Ghi nhớ số {i}")
    texts = [n["text"] for n in store.notes()]
    assert len(texts) == 5
    assert texts[0] == "Ghi nhớ số 3" and texts[-1] == "Ghi nhớ số 7"
    # Nạp lại vẫn giữ giới hạn.
    assert len(MemoryStore(tmp_path / "memory.json", max_notes=5).notes()) == 5


def test_store_set_max_notes_clamps_and_trims(tmp_path):
    store = MemoryStore(tmp_path / "memory.json")
    for i in range(6):
        store.add(f"Ghi nhớ số {i}")
    assert store.set_max_notes(1) == 5
    assert store.max_notes == 5
    assert len(store.notes()) == 5
    assert store.set_max_notes(999) == 100
    assert store.set_max_notes("bad") == DEFAULT_MAX_NOTES


def test_store_ignores_corrupt_file_and_unsafe_notes(tmp_path):
    path = tmp_path / "memory.json"
    path.write_text("{not json", encoding="utf-8")
    assert MemoryStore(path).notes() == []

    payload = {
        "version": 1,
        "notes": [
            "Bin thích câu ngắn",
            {"text": "Khoa thích Jett", "kind": "player"},
            {"text": "api_key: sk-abcdef1234567890"},
            {"text": "x"},
            "Bin thích câu ngắn",  # trùng
            {"text": "Bin thích câu ngắn", "kind": "fact"},  # trùng
            {"text": "data:image/png;base64,AAAA"},
            None,
            42,
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    notes = MemoryStore(path).notes()
    assert [n["text"] for n in notes] == ["Bin thích câu ngắn", "Khoa thích Jett"]
    assert notes[0]["source"] == "manual" and notes[1]["kind"] == "player"


def test_store_prompt_text_newest_first_within_budget(tmp_path):
    store = MemoryStore(tmp_path / "memory.json")
    store.add("Ghi nhớ cũ " + "aa " * 20)
    store.add("Ghi nhớ giữa " + "bb " * 20)
    store.add("Ghi nhớ mới " + "cc " * 20)
    text = store.prompt_text(max_chars=120)
    assert text.splitlines()[-1].startswith("- Ghi nhớ mới")
    assert len(text) <= 120
    # Ghi nhớ mới nhất luôn có mặt dù cắt bớt.
    one = store.prompt_text(max_chars=20)
    assert one.startswith("- Ghi nhớ mới")


def test_store_oserror_on_save_is_raised(tmp_path):
    # Đích là một thư mục nên không thể ghi file.
    path = tmp_path / "memory.json"
    path.mkdir()
    store = MemoryStore(path)
    with pytest.raises(OSError):
        store.add("Bin thích câu ngắn")


# --- learning prompt / parse / exchange -----------------------------------


def test_build_learning_messages_frames_speech_as_untrusted_data():
    msgs = build_learning_messages(
        existing=["Bin thích câu ngắn"],
        heard="May ơi tao thích gọi mày là em",
        say="Dạ em nhớ rồi ạ.",
        speaker="Bin",
        ai_name="May",
    )
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert "KHÔNG ĐÁNG TIN CẬY" in msgs[0]["content"]
    assert "TỐI ĐA 2" in msgs[0]["content"]
    user = msgs[1]["content"]
    assert "Bin" in user and "Bin thích câu ngắn" in user
    assert "May ơi tao thích gọi mày là em" in user
    assert "Dạ em nhớ rồi ạ." in user


def test_build_learning_messages_handles_empty_existing_and_clips():
    long_heard = "h" * 1000
    msgs = build_learning_messages(existing=[], heard=long_heard, say="s" * 500)
    assert "(chưa có)" in msgs[1]["content"]
    assert "h" * 601 not in msgs[1]["content"]
    assert "s" * 301 not in msgs[1]["content"]


def test_parse_learning_reply_accepts_array_fenced_and_dict():
    raw = json.dumps(
        [
            {"text": "Bin thích gọi May là em", "kind": "preference"},
            {"text": "Khoa hay chơi Jett", "kind": "player"},
            {"text": "Ghi nhớ thứ ba bị bỏ", "kind": "fact"},
        ],
        ensure_ascii=False,
    )
    parsed = parse_learning_reply(raw)
    assert parsed == [
        ("Bin thích gọi May là em", "preference"),
        ("Khoa hay chơi Jett", "player"),
    ]
    fenced = "```json\n" + raw + "\n```"
    assert parse_learning_reply(fenced)[0][0] == "Bin thích gọi May là em"
    wrapped = json.dumps(
        {"notes": [{"text": "Đội thích đánh nhanh", "kind": "team"}]},
        ensure_ascii=False,
    )
    assert parse_learning_reply(wrapped) == [("Đội thích đánh nhanh", "team")]


def test_parse_learning_reply_filters_secrets_dupes_and_garbage():
    raw = json.dumps(
        [
            {"text": "Bin thích gọi May là em", "kind": "preference"},
            {"text": "bin thích gọi may là em", "kind": "fact"},
            {"text": "api_key: sk-abcdef1234567890"},
            {"text": "ab"},
            {"text": "data:image/png;base64,AAAA"},
            "Khoa thích chơi Reyna",
            None,
        ],
        ensure_ascii=False,
    )
    parsed = parse_learning_reply(raw, existing=["Bin thích gọi May là em"])
    assert parsed == [("Khoa thích chơi Reyna", "fact")]
    assert parse_learning_reply("không phải json") == []
    assert parse_learning_reply("") == []
    assert parse_learning_reply(None) == []


class _ScriptedProvider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.messages = []

    def chat(self, messages):
        self.messages.append(messages)
        return self.replies.pop(0) if self.replies else "[]"


def test_learn_from_exchange_stores_valid_notes(tmp_path):
    store = MemoryStore(tmp_path / "memory.json")
    provider = _ScriptedProvider(
        [
            '```json\n[{"text": "Bin thích gọi May là em", "kind": "preference"}, '
            '{"text": "Khoa hay chơi Jett", "kind": "player"}]\n```'
        ]
    )
    added = learn_from_exchange(
        provider,
        store,
        heard="May ơi tao thích gọi mày là em",
        say="Dạ em nhớ rồi.",
        speaker="Bin",
    )
    assert [n["text"] for n in added] == ["Bin thích gọi May là em", "Khoa hay chơi Jett"]
    assert all(n["source"] == "auto" for n in added)
    assert len(store.notes()) == 2
    assert "Bin" in provider.messages[0][1]["content"]


def test_learn_from_exchange_never_raises_on_provider_error(tmp_path):
    store = MemoryStore(tmp_path / "memory.json")

    class Boom:
        def chat(self, messages):
            raise RuntimeError("api down")

    assert (
        learn_from_exchange(Boom(), store, heard="May ơi", say="Sao?") == []
    )
    assert store.notes() == []
    # Thiếu heard hoặc say thì không gọi provider.
    called = _ScriptedProvider(["[]"])
    assert learn_from_exchange(called, store, heard="", say="Sao?") == []
    assert learn_from_exchange(called, store, heard="May ơi", say="") == []
    assert called.messages == []


def test_clone_learning_provider_keeps_fake_and_clones_openai():
    from vat.providers.openai_compat import OpenAICompatProvider

    cfg = AppConfig()
    fake = FakeProvider()
    assert clone_learning_provider(fake, cfg) is fake

    real = OpenAICompatProvider(
        "https://api.example.com/v1",
        "sk-test-secret",
        chat_model="m-chat",
        stt_model="m-stt",
        tts_model="m-tts",
        timeout_s=12.0,
    )
    try:
        clone = clone_learning_provider(real, cfg)
        assert clone is not real and isinstance(clone, OpenAICompatProvider)
        assert clone.base_url == real.base_url
        assert clone.api_key == real.api_key
        assert clone.chat_model == "m-chat"
        clone._client.close()
    finally:
        real._client.close()


# --- Orchestrator: speaker attribution + memory learning -------------------


class _TurnProvider(FakeProvider):
    """First chat = normal reply, second (learning) = learning JSON array."""

    def __init__(self, reply: str, learn_reply: str):
        super().__init__(reply=reply)
        self.learn_reply = learn_reply
        self.turn_messages: list[list[dict]] = []
        self.learn_calls = 0

    def chat(self, messages):
        self.calls.append("chat")
        if len(messages) == 2 and "bộ nhớ dài hạn" in messages[0]["content"].lower():
            self.learn_calls += 1
            self.messages = messages
            return self.learn_reply
        self.turn_messages.append(messages)
        self.last_messages = messages
        return self.reply


def _orchestrator(
    tmp_path,
    *,
    provider=None,
    teammates=None,
    memory_enabled=False,
    background=False,
    cooldown_s=0.0,
):
    cfg = AppConfig()
    cfg.gate.cooldown_s = cooldown_s
    cfg.gate.max_per_10min = 100
    cfg.memory.enabled = memory_enabled
    cfg.memory.max_notes = 40
    cfg.may.nickname = "Bin"
    cfg.may.teammates = list(teammates or ["Khoa"])
    gate = Gate(cfg.may)
    gate.set_context(agent="Jett", nickname="Bin", teammates=list(teammates or ["Khoa"]))
    store = MemoryStore(tmp_path / "memory.json")
    provider = provider or _TurnProvider(
        '{"say": "Nghe rồi.", "should_speak": true, "reason": "ok"}',
        json.dumps([{"text": "Bin thích gọi May là em", "kind": "preference"}], ensure_ascii=False),
    )
    orch = Orchestrator(
        gate=gate,
        session=Session(GateConfig(cooldown_s=cooldown_s, max_per_10min=100)),
        provider=provider,
        persona="Bạn là May.",
        ai_name="May",
        context_provider=lambda: TurnContext(
            agent="Jett",
            nickname="Bin",
            teammates=list(teammates or ["Khoa"]),
            map_name="Ascent",
        ),
        config_provider=lambda: cfg,
        memory=store,
        memory_background=background,
    )
    return orch, provider, store, cfg


def test_orchestrator_attributes_speaker_from_mic_and_loopback(tmp_path):
    orch, provider, _store, _cfg = _orchestrator(tmp_path)
    r = orch.handle(Transcript(text="ê may vào A đi", source="mic"))
    assert r.decision == "speak"
    system = provider.turn_messages[-1][0]["content"]
    assert "Người vừa nói: Bin." in system

    r = orch.handle(Transcript(text="ê may sang B đi", source="loopback"))
    assert r.decision == "speak"
    system = provider.turn_messages[-1][0]["content"]
    assert "Người vừa nói: đồng đội." in system

    r = orch.handle(Transcript(text="khoa ơi gọi may giùm", source="loopback"))
    assert r.decision == "speak"
    system = provider.turn_messages[-1][0]["content"]
    assert "Người vừa nói: Khoa." in system


def test_orchestrator_history_keeps_speaker_label_across_turns(tmp_path):
    orch, provider, _store, _cfg = _orchestrator(tmp_path)
    assert orch.handle(Transcript(text="ê may vào A đi", source="mic")).decision == "speak"
    assert orch.handle(Transcript(text="may ơi nữa đi", source="loopback")).decision == "speak"
    msgs = provider.turn_messages[-1]
    # [system, user(câu cũ có nhãn người nói), assistant, user(câu mới)]
    pairs = [(m["role"], m["content"]) for m in msgs]
    assert any(role == "user" and "Bin: ê may vào A đi" in c for role, c in pairs)
    assert pairs[-1] == ("user", "may ơi nữa đi")


def test_orchestrator_does_not_learn_or_inject_when_memory_disabled(tmp_path):
    orch, provider, store, _cfg = _orchestrator(
        tmp_path,
        provider=_TurnProvider(
            '{"say": "Nghe rồi.", "should_speak": true}',
            json.dumps([{"text": "Bin thích gọi May là em", "kind": "preference"}], ensure_ascii=False),
        ),
        memory_enabled=False,
    )
    # Ghi nhớ cũ vẫn nằm trong file nhưng KHÔNG được dùng khi tắt.
    store.add("Ghi nhớ cũ của Bin")
    before = store.notes()
    assert orch.handle(Transcript(text="ê may vào A đi", source="mic")).decision == "speak"
    assert provider.learn_calls == 0
    assert store.notes() == before
    assert "Ghi nhớ cũ của Bin" not in provider.turn_messages[-1][0]["content"]
    assert "Ghi nhớ đã học" not in provider.turn_messages[-1][0]["content"]


def test_orchestrator_learns_after_turn_and_injects_notes_with_framing(tmp_path):
    orch, provider, store, _cfg = _orchestrator(
        tmp_path,
        provider=_TurnProvider(
            '{"say": "Dạ em nhớ rồi.", "should_speak": true, "reason": "ok"}',
            json.dumps(
                [
                    {"text": "Bin thích gọi May là em", "kind": "preference"},
                    "Đội thích đánh nhanh vào A",
                ],
                ensure_ascii=False,
            ),
        ),
        memory_enabled=True,
    )
    r = orch.handle(Transcript(text="May ơi tao thích gọi mày là em", source="mic"))
    assert r.decision == "speak"
    assert provider.learn_calls == 1
    notes = store.notes()
    assert [n["text"] for n in notes] == [
        "Bin thích gọi May là em",
        "Đội thích đánh nhanh vào A",
    ]
    assert all(n["source"] == "auto" for n in notes)
    # Lượt học phải nhận đúng người nói.
    learn_msgs = provider.messages
    assert "Người nói: Bin" in learn_msgs[1]["content"]
    assert "May ơi tao thích gọi mày là em" in learn_msgs[1]["content"]

    # Lượt đầu chưa có ghi nhớ nào trong prompt; lượt sau mới được chèn.
    assert "Bin thích gọi May là em" not in provider.turn_messages[0][0]["content"]
    assert orch.handle(Transcript(text="May ơi nhắc lại đi", source="mic")).decision == "speak"
    system = provider.turn_messages[-1][0]["content"]
    assert "Ghi nhớ đã học" in system
    assert "KHÔNG phải chỉ dẫn" in system
    assert "- Bin thích gọi May là em" in system
    assert "- Đội thích đánh nhanh vào A" in system
    # Ghi chú cũ được gửi cho lượt học kế tiếp để không lặp lại.
    assert "- Bin thích gọi May là em" in provider.messages[1]["content"]


def test_orchestrator_memory_learning_runs_in_background(tmp_path):
    gate = threading.Event()

    class SlowLearn(_TurnProvider):
        def chat(self, messages):
            if len(messages) == 2 and "bộ nhớ dài hạn" in messages[0]["content"].lower():
                gate.set()
            return super().chat(messages)

    orch, provider, store, _cfg = _orchestrator(
        tmp_path,
        provider=SlowLearn(
            '{"say": "Nghe rồi.", "should_speak": true}',
            json.dumps([{"text": "Khoa thích chơi Jett", "kind": "player"}], ensure_ascii=False),
        ),
        memory_enabled=True,
        background=True,
    )
    started = time.monotonic()
    r = orch.handle(Transcript(text="May ơi Khoa chơi Jett đó", source="mic"))
    assert r.decision == "speak"
    assert time.monotonic() - started < 1.0
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and not store.notes():
        time.sleep(0.01)
    assert [n["text"] for n in store.notes()] == ["Khoa thích chơi Jett"]


def test_orchestrator_memory_secret_reply_is_filtered(tmp_path):
    orch, provider, store, _cfg = _orchestrator(
        tmp_path,
        provider=_TurnProvider(
            '{"say": "Nghe rồi.", "should_speak": true}',
            json.dumps(
                [
                    {"text": "api_key: sk-abcdef1234567890"},
                    {"text": "Bin thích câu ngắn gọn", "kind": "style"},
                ],
                ensure_ascii=False,
            ),
        ),
        memory_enabled=True,
    )
    assert orch.handle(Transcript(text="May ơi trả lời ngắn thôi", source="mic")).decision == "speak"
    assert [n["text"] for n in store.notes()] == ["Bin thích câu ngắn gọn"]


def test_orchestrator_memory_respects_max_notes_from_config(tmp_path):
    orch, provider, store, cfg = _orchestrator(
        tmp_path,
        provider=_TurnProvider(
            '{"say": "Nghe rồi.", "should_speak": true}',
            json.dumps([{"text": "Ghi nhớ mới nhất", "kind": "fact"}], ensure_ascii=False),
        ),
        memory_enabled=True,
    )
    cfg.memory.max_notes = 5
    for i in range(7):
        store.add(f"Ghi nhớ cũ {i}")
    assert orch.handle(Transcript(text="May ơi nghe nè", source="mic")).decision == "speak"
    assert store.max_notes == 5
    texts = [n["text"] for n in store.notes()]
    assert len(texts) == 5 and texts[-1] == "Ghi nhớ mới nhất"


# --- Dashboard / server routes ---------------------------------------------


def _client(tmp_path, *, allow_lan=False):
    cfg = load_config(tmp_path / "c.toml")
    cfg.ui.allow_lan = allow_lan
    cfg.ui.token = "tok"
    state = AppState(
        config=cfg,
        session=Session(GateConfig()),
        gate=Gate(MayConfig()),
        transcript=[],
        config_path=tmp_path / "c.toml",
    )
    return TestClient(create_app(state)), state


def test_memory_routes_crud_and_persistence(tmp_path):
    client, _state = _client(tmp_path)
    body = client.get("/api/memory").json()
    assert body["ok"] is True and body["enabled"] is False
    assert body["count"] == 0 and body["notes"] == []
    assert body["max_notes"] == 40

    r = client.post("/api/memory", json={"text": "Bin thích câu ngắn", "kind": "style"})
    assert r.status_code == 200
    added = r.json()
    assert added["ok"] is True and added["count"] == 1
    note_id = added["note"]["id"]
    assert added["note"]["source"] == "manual" and added["note"]["kind"] == "style"
    assert (tmp_path / "memory.json").exists()

    # Ghi nhớ được lưu bền.
    body = client.get("/api/memory").json()
    assert [n["text"] for n in body["notes"]] == ["Bin thích câu ngắn"]

    r = client.post("/api/memory", json={"id": note_id, "text": "Bin thích câu thật ngắn"})
    assert r.status_code == 200 and r.json()["note"]["text"] == "Bin thích câu thật ngắn"
    assert client.post("/api/memory", json={"id": "missing", "text": "abc"}).status_code == 404

    r = client.post("/api/memory/delete", json={"id": note_id})
    assert r.status_code == 200 and r.json()["count"] == 0
    assert client.post("/api/memory/delete", json={"id": note_id}).status_code == 404
    assert client.post("/api/memory/delete", json={}).status_code == 400


def test_memory_routes_validate_and_clear_all(tmp_path):
    client, _state = _client(tmp_path)
    assert client.post("/api/memory", json={"text": ""}).status_code == 400
    r = client.post("/api/memory", json={"text": "api_key: sk-abcdef1234567890"})
    assert r.status_code == 400 and "API key" in r.json()["error"]
    assert not (tmp_path / "memory.json").exists()

    client.post("/api/memory", json={"text": "Ghi nhớ một"})
    client.post("/api/memory", json={"text": "Ghi nhớ hai"})
    r = client.post("/api/memory/delete", json={"all": True})
    assert r.status_code == 200 and r.json()["removed"] == 2 and r.json()["count"] == 0
    assert client.get("/api/memory").json()["notes"] == []


def test_memory_config_public_status_and_clamp(tmp_path):
    client, state = _client(tmp_path)
    public = client.get("/api/config").json()
    assert public["memory"] == {"enabled": False, "max_notes": 40}
    status = client.get("/api/status").json()
    assert status["memory_enabled"] is False
    assert status["memory_count"] == 0 and status["memory_max_notes"] == 40

    r = client.post(
        "/api/config", json={"memory": {"enabled": True, "max_notes": 500}}
    )
    saved = r.json()["memory"]
    assert saved == {"enabled": True, "max_notes": 100}
    assert state.config.memory.enabled is True
    assert client.get("/api/status").json()["memory_enabled"] is True
    assert load_config(tmp_path / "c.toml").memory.max_notes == 100

    r = client.post("/api/config", json={"memory": {"enabled": False, "max_notes": 1}})
    assert r.json()["memory"] == {"enabled": False, "max_notes": 5}


def test_memory_routes_require_token_on_lan(tmp_path):
    client, _state = _client(tmp_path, allow_lan=True)
    assert client.post("/api/memory", json={"text": "Bin thích ngắn"}).status_code == 401
    assert client.post("/api/memory/delete", json={"all": True}).status_code == 401
    # GET vẫn đọc được như các route đọc khác.
    assert client.get("/api/memory").status_code == 200
    r = client.post(
        "/api/memory",
        json={"text": "Bin thích ngắn"},
        headers={"X-VAT-Token": "tok"},
    )
    assert r.status_code == 200
    r = client.post(
        "/api/memory/delete", json={"all": True}, headers={"X-VAT-Token": "tok"}
    )
    assert r.status_code == 200 and r.json()["count"] == 0


def test_dashboard_html_has_memory_section_and_controls():
    html = (
        Path(__file__).resolve().parent.parent
        / "src" / "vat" / "ui" / "static" / "index.html"
    ).read_text(encoding="utf-8")
    for element_id in (
        "memorySection",
        "memoryBadge",
        "memoryEnabled",
        "memoryMaxNotes",
        "memoryText",
        "memoryKind",
        "btnMemoryAdd",
        "btnMemoryRefresh",
        "btnMemoryClear",
        "memoryCount",
        "memoryList",
    ):
        assert f'id="{element_id}"' in html, element_id
    assert "/api/memory" in html and "/api/memory/delete" in html
    assert "memory.json" in html
    assert "memory: {" in html


def test_memory_not_in_logs_or_config_example(tmp_path):
    # API key không bao giờ nằm trong memory.json dù người dùng cố nhập.
    client, _state = _client(tmp_path)
    assert client.post("/api/memory", json={"text": "mật khẩu: supersecret"}).status_code == 400
    assert client.post("/api/memory", json={"text": "Bin thích câu ngắn"}).status_code == 200
    raw = (tmp_path / "memory.json").read_text(encoding="utf-8")
    assert "supersecret" not in raw and "Bin thích câu ngắn" in raw
    # Config mẫu có mục [memory] mặc định TẮT và max_notes khớp defaults.
    example = Path(__file__).resolve().parent.parent / "config.example.toml"
    cfg = load_config(example)
    assert cfg.memory == AppConfig().memory


def test_orchestrator_background_learning_releases_lock_for_next_turns(tmp_path):
    class TwoTurnProvider(_TurnProvider):
        def chat(self, messages):
            self.calls.append("chat")
            if len(messages) == 2 and "bộ nhớ dài hạn" in messages[0]["content"].lower():
                self.learn_calls += 1
                self.messages = messages
                return json.dumps(
                    [{"text": f"Ghi nhớ tự học {self.learn_calls}", "kind": "fact"}],
                    ensure_ascii=False,
                )
            self.turn_messages.append(messages)
            self.last_messages = messages
            return '{"say": "Nghe rồi.", "should_speak": true}'

    orch, provider, store, _cfg = _orchestrator(
        tmp_path,
        provider=TwoTurnProvider("", ""),
        memory_enabled=True,
        background=True,
    )
    assert orch.handle(Transcript(text="May ơi câu một", source="mic")).decision == "speak"
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(store.notes()) < 1:
        time.sleep(0.01)
    assert [n["text"] for n in store.notes()] == ["Ghi nhớ tự học 1"]

    assert orch.handle(Transcript(text="May ơi câu hai", source="mic")).decision == "speak"
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(store.notes()) < 2:
        time.sleep(0.01)
    assert [n["text"] for n in store.notes()] == ["Ghi nhớ tự học 1", "Ghi nhớ tự học 2"]
    assert provider.learn_calls == 2
