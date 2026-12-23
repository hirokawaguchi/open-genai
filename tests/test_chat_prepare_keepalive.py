"""添付の準備中に、空の text 行で接続を維持する。"""

from __future__ import annotations

import asyncio
import json

from conftest import load_service_module


def _chunks(llm, messages, model=None):
    async def collect():
        out = []
        async for chunk in llm.chat_stream(messages, model or {"modelId": "qwen2.5:7b"}):
            out.append(json.loads(chunk))
        return out

    return asyncio.run(collect())


def _keepalive_lines(chunks: list[dict]) -> list[dict]:
    return [c for c in chunks if c.get("text") == "" and "stopReason" not in c]


def test_prepare_keepalive_while_attachment_work_is_slow(monkeypatch) -> None:
    llm = load_service_module("backend/app/llm.py")
    monkeypatch.setattr(llm, "CHAT_PREPARE_KEEPALIVE_SEC", 0.02)

    async def slow(_messages, _model, _events=None):
        await asyncio.sleep(0.07)
        return [{"role": "user", "content": "hi"}], []

    async def lines(*_args, **_kwargs):
        yield "data: [DONE]\n"

    monkeypatch.setattr(llm, "_prepare_openai_messages", slow)
    monkeypatch.setattr(llm, "iter_chat_lines", lines)
    chunks = _chunks(llm, [{"role": "user", "content": "質問"}])
    assert len(_keepalive_lines(chunks)) >= 1
    assert chunks[-1]["stopReason"] == "stop"


def test_prepare_skips_keepalive_when_work_is_fast(monkeypatch) -> None:
    llm = load_service_module("backend/app/llm.py")
    monkeypatch.setattr(llm, "CHAT_PREPARE_KEEPALIVE_SEC", 5)

    async def fast(_messages, _model, _events=None):
        return [{"role": "user", "content": "hi"}], []

    async def lines(*_args, **_kwargs):
        yield "data: [DONE]\n"

    monkeypatch.setattr(llm, "_prepare_openai_messages", fast)
    monkeypatch.setattr(llm, "iter_chat_lines", lines)
    chunks = _chunks(llm, [{"role": "user", "content": "質問"}])
    assert _keepalive_lines(chunks) == []


def test_large_attachment_notice_is_sent_once(monkeypatch) -> None:
    llm = load_service_module("backend/app/llm.py")
    monkeypatch.setattr(llm, "CHAT_PREPARE_KEEPALIVE_SEC", 5)
    monkeypatch.setattr(llm, "CHAT_DOC_INLINE_CHARS", 10)

    async def huge(_message):
        return [("large.pdf", "x" * 20)]

    async def fake_condense(name, text, question, llm_call):
        return text[:10], "note"

    async def lines(*_args, **_kwargs):
        yield "data: [DONE]\n"

    monkeypatch.setattr(llm, "_extract_doc_texts_full", huge)
    monkeypatch.setattr(llm, "condense_document", fake_condense)
    monkeypatch.setattr(llm, "iter_chat_lines", lines)
    chunks = _chunks(
        llm,
        [
            {
                "role": "user",
                "content": "要約",
                "extraData": [
                    {
                        "type": "file",
                        "name": "large.pdf",
                        "source": {
                            "type": "base64",
                            "mediaType": "application/pdf",
                            "data": "QQ==",
                        },
                    }
                ],
            }
        ],
    )
    notices = [c for c in chunks if "添付資料が大きいため" in c.get("text", "")]
    assert len(notices) == 1
