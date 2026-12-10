import pytest

from app.tasklog_draft import DraftError, parse_draft, user_prompt


def test_parse_completion_strips_a_fence():
    raw = """```json
{"completionText":"案内文が窓口に置いてある","checks":["案内文がある","置き場所が決まっている","余分な項目"]}
```"""
    parsed = parse_draft("completion", raw)
    assert parsed["completionText"] == "案内文が窓口に置いてある"
    assert parsed["checks"] == ["案内文がある", "置き場所が決まっている", "余分な項目"]


def test_parse_titles_drops_blanks():
    parsed = parse_draft("titles", '{"titles":["窓口の案内","", "混雑の整理"]}')
    assert parsed["titles"] == ["窓口の案内", "混雑の整理"]


def test_parse_rejects_a_sentence():
    with pytest.raises(DraftError):
        parse_draft("detail", "背景を書いてください。")


def test_prompt_names_the_source():
    text = user_prompt("wiki", "窓口の案内", "", "")
    assert "窓口の案内" in text
    assert "JSON" in text
