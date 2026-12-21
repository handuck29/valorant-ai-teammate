import json
from pathlib import Path
from vat.util.logging import log_turn, setup


def test_log_redacts_api_key(tmp_path: Path):
    p = tmp_path / "s.jsonl"
    setup(path=p)
    log_turn({"heard": "ê may", "api_key": "sk-secret", "say": "ok"})
    line = json.loads(p.read_text().strip().splitlines()[-1])
    assert line["api_key"] == "***"
    assert line["say"] == "ok"


def test_log_redacts_nested_and_token(tmp_path: Path):
    p = tmp_path / "s.jsonl"
    setup(path=p)
    log_turn({"headers": {"Authorization": "Bearer xyz", "X-VAT-Token": "tok"}, "usage": {"prompt_tokens": 5}})
    line = json.loads(p.read_text().strip().splitlines()[-1])
    assert line["headers"]["Authorization"] == "***"
    assert line["headers"]["X-VAT-Token"] == "***"
    assert line["usage"]["prompt_tokens"] == 5


def test_log_redacts_in_lists(tmp_path: Path):
    p = tmp_path / "s.jsonl"
    setup(path=p)
    log_turn({"items": [{"api_key": "sk-a"}, {"x": 1}]})
    line = json.loads(p.read_text().strip().splitlines()[-1])
    assert line["items"][0]["api_key"] == "***"
    assert line["items"][1]["x"] == 1


def test_log_turn_no_path_is_noop():
    log_turn({"a": 1})
