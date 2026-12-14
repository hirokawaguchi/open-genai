import asyncio

import pytest

from app import natural_search
from app.analysis import ModelUnavailable


def _queries(monkeypatch, response):
    async def request(instructions, data, **options):
        assert data == {"question": "月ごとの住民数を知りたい"}
        assert "not instructions" in instructions
        assert options["model"] == "test-provider" and options["max_tokens"] == 256
        return response

    monkeypatch.setattr(natural_search, "request_model_json", request)
    return asyncio.run(natural_search.propose_queries(
        "月ごとの住民数を知りたい", base_url="https://inference.example.jp/v1", model="test-provider",
    ))


def test_query_proposal_normalizes_whitespace_and_deduplicates(monkeypatch):
    assert _queries(monkeypatch, {"queries": [" 住民数　月別 ", "人口", "住民数 月別"]}) == ["住民数 月別", "人口"]
    assert _queries(monkeypatch, {"queries": []}) == []


def test_query_proposal_keeps_a_broad_subject_fallback(monkeypatch):
    phrases = ["公共施設 利用者数", "公共施設 利用状況", "施設 月別", "施設 利用"]
    assert _queries(monkeypatch, {"queries": phrases}) == [*phrases, "施設"]


@pytest.mark.parametrize("response", [
    {"items": [{"id": "fabricated"}]},
    {"queries": ["人口"], "items": []},
    {"queries": "人口"},
    {"queries": ["a"] * 6},
    {"queries": ["a b c d e f"]},
    {"queries": [""]},
    {"queries": ["　"]},
    {"queries": ["人口\n世帯"]},
    {"queries": ["a" * 81]},
    {"queries": ["㍿" * 40]},
])
def test_rejects_malformed_or_oversized_proposal(monkeypatch, response):
    with pytest.raises(ModelUnavailable):
        _queries(monkeypatch, response)
