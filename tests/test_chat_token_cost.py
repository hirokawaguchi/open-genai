"""チャットの出力上限、高いモデルへの長い貼り付け、監査のトークン数。"""

from __future__ import annotations

import asyncio
import json
import sqlite3

from conftest import load_service_module


def _chunks(llm, messages, model):
    async def collect():
        out = []
        async for chunk in llm.chat_stream(messages, model):
            out.append(json.loads(chunk))
        return out

    return asyncio.run(collect())


def test_chat_stream_caps_output_and_keeps_usage(monkeypatch) -> None:
    monkeypatch.setenv("CHAT_MAX_OUTPUT_TOKENS", "4096")
    llm = load_service_module("backend/app/llm.py")
    seen: dict[str, object] = {}

    async def prepare(_messages, _model, _events=None):
        return [{"role": "user", "content": "hi"}], []

    async def lines(endpoint, payload, _timeout):
        seen["max_tokens"] = endpoint.extra_body.get("max_tokens")
        seen["stream_options"] = payload.get("stream_options")
        yield 'data: {"choices":[{"delta":{"content":"ok"}}]}\n'
        yield (
            'data: {"choices":[],"usage":'
            '{"prompt_tokens":11,"completion_tokens":2,"total_tokens":13}}\n'
        )
        yield "data: [DONE]\n"

    provider = llm.Provider(
        name="openai",
        base_url="https://example.test/v1",
        extra_body={"max_tokens": 32768},
        models=["gpt-4.1"],
    )
    monkeypatch.setattr(llm, "_prepare_openai_messages", prepare)
    monkeypatch.setattr(llm, "iter_chat_lines", lines)
    monkeypatch.setattr(llm, "_provider_for", lambda _model_id: provider)
    chunks = _chunks(llm, [{"role": "user", "content": "質問"}], {"modelId": "gpt-4.1"})
    assert seen["max_tokens"] == 4096
    assert seen["stream_options"] == {"include_usage": True}
    assert chunks[-1]["stopReason"] == "stop"
    assert chunks[-1]["usage"]["promptTokens"] == 11
    assert chunks[-1]["usage"]["completionTokens"] == 2
    assert chunks[-1]["usage"]["totalTokens"] == 13


def test_premium_paste_is_condensed(monkeypatch) -> None:
    monkeypatch.setenv("CHAT_LARGE_PASTE_CHARS", "100")
    llm = load_service_module("backend/app/llm.py")

    async def summarize(_messages):
        return "短い要約"

    monkeypatch.setattr(llm, "_summarize_history", summarize)
    monkeypatch.setattr(
        llm, "_charges_token_premium", lambda model_id: model_id == "gpt-4.1"
    )
    text = "依頼" + ("本" * 400)
    out, notes = asyncio.run(
        llm._prepare_openai_messages(
            [{"role": "user", "content": text}],
            {"modelId": "gpt-4.1"},
        )
    )
    assert "短い要約" in out[-1]["content"]
    assert len(out[-1]["content"]) < len(text)
    assert notes


def test_cheap_model_keeps_a_large_paste(monkeypatch) -> None:
    monkeypatch.setenv("CHAT_LARGE_PASTE_CHARS", "100")
    llm = load_service_module("backend/app/llm.py")
    monkeypatch.setattr(llm, "_charges_token_premium", lambda _model_id: False)
    text = "本" * 400
    out, notes = asyncio.run(
        llm._prepare_openai_messages(
            [{"role": "user", "content": text}],
            {"modelId": "gpt-oss-120b"},
        )
    )
    assert out[-1]["content"] == text
    assert notes == []


def test_cloud_and_named_providers_are_premium(monkeypatch) -> None:
    llm = load_service_module("backend/app/llm.py")
    monkeypatch.setattr(
        llm,
        "_MODEL_INDEX",
        {
            "gpt-4.1": llm.Provider(name="openai", base_url="https://example.test/v1"),
            "claude-sonnet-4-6": llm.Provider(
                name="anthropic", base_url="https://example.test/v1"
            ),
            "gpt-oss-120b": llm.Provider(name="sakura", base_url="https://example.test/v1"),
            "gemini-3.6-flash": llm.Provider(
                name="gemini", base_url="https://example.test/v1"
            ),
        },
    )
    assert llm._charges_token_premium("gpt-4.1")
    assert llm._charges_token_premium("claude-sonnet-4-6")
    assert llm._charges_token_premium("glm-5.2:cloud")
    assert llm._charges_token_premium("gpt-oss:120b-cloud")
    assert not llm._charges_token_premium("gpt-oss-120b")
    assert not llm._charges_token_premium("gemini-3.6-flash")


def test_audit_keeps_provider_token_counts(tmp_path, monkeypatch) -> None:
    db = tmp_path / "audit.db"
    with sqlite3.connect(db) as conn:
        conn.execute(
            """
            CREATE TABLE audit_logs (
                id TEXT PRIMARY KEY,
                ts INTEGER NOT NULL,
                tsIso TEXT NOT NULL,
                userId TEXT NOT NULL DEFAULT '',
                userEmail TEXT NOT NULL DEFAULT '',
                userName TEXT NOT NULL DEFAULT '',
                groups TEXT NOT NULL DEFAULT '[]',
                action TEXT NOT NULL,
                method TEXT,
                path TEXT,
                usecase TEXT,
                chatId TEXT,
                teamId TEXT,
                exAppId TEXT,
                model TEXT,
                inputChars INTEGER,
                outputChars INTEGER,
                inputText TEXT,
                outputText TEXT,
                status INTEGER,
                latencyMs INTEGER,
                ip TEXT,
                userAgent TEXT,
                sessionId TEXT
            )
            """
        )
    monkeypatch.setenv("AUDIT_DB_PATH", str(db))
    audit = load_service_module("backend/app/audit.py")
    audit.init_db()
    row = {column: None for column in audit._COLUMNS}
    row.update(
        {
            "id": "1",
            "ts": 1,
            "tsIso": "t",
            "userId": "u",
            "userEmail": "",
            "userName": "",
            "groups": "[]",
            "action": "predict.stream",
            "promptTokens": 11,
            "completionTokens": 2,
            "totalTokens": 13,
        }
    )
    with audit._connect() as conn:
        audit._write_batch(conn, [row])
        got = conn.execute(
            "SELECT promptTokens, completionTokens, totalTokens FROM audit_logs"
        ).fetchone()
    assert (got["promptTokens"], got["completionTokens"], got["totalTokens"]) == (11, 2, 13)
    assert audit._usage_from_ndjson(
        '{"text":"ok"}\n'
        '{"text":"","stopReason":"stop","usage":'
        '{"promptTokens":11,"completionTokens":2,"totalTokens":13}}\n'
    )["totalTokens"] == 13
