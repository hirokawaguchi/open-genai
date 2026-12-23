"""チャット添付の抽出は別スレッドで一度だけ行い、保存済みファイルを読む。"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from pathlib import Path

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


def _file_message(data: str, *, source_type: str = "base64", name: str = "a.pdf") -> dict:
    return {
        "role": "user",
        "content": "要約して",
        "extraData": [
            {
                "type": "file",
                "name": name,
                "source": {
                    "type": source_type,
                    "mediaType": "application/pdf",
                    "data": data,
                },
            }
        ],
    }


def test_extract_runs_once_per_prepare(monkeypatch) -> None:
    llm = load_service_module("backend/app/llm.py")
    calls = {"n": 0}

    def counted(name, media_type, data):
        calls["n"] += 1
        return "本文です"

    async def fake_condense(name, text, question, llm_call):
        return text, ""

    async def lines(*_args, **_kwargs):
        yield "data: [DONE]\n"

    monkeypatch.setattr(llm, "extract_doc_text_full", counted)
    monkeypatch.setattr(llm, "condense_document", fake_condense)
    monkeypatch.setattr(llm, "iter_chat_lines", lines)
    payload = base64.b64encode(b"%PDF-dummy").decode("ascii")
    chunks = _chunks(llm, [_file_message(payload)])
    assert calls["n"] == 1
    assert chunks[-1]["stopReason"] == "stop"


def test_blocking_extract_still_emits_keepalive(monkeypatch) -> None:
    llm = load_service_module("backend/app/llm.py")
    monkeypatch.setattr(llm, "CHAT_PREPARE_KEEPALIVE_SEC", 0.02)

    def slow_extract(name, media_type, data):
        time.sleep(0.08)
        return "遅い抽出"

    async def fake_condense(name, text, question, llm_call):
        return text, ""

    async def lines(*_args, **_kwargs):
        yield "data: [DONE]\n"

    monkeypatch.setattr(llm, "extract_doc_text_full", slow_extract)
    monkeypatch.setattr(llm, "condense_document", fake_condense)
    monkeypatch.setattr(llm, "iter_chat_lines", lines)
    payload = base64.b64encode(b"%PDF-dummy").decode("ascii")
    chunks = _chunks(llm, [_file_message(payload)])
    assert chunks[0]["text"] == ""
    assert len(_keepalive_lines(chunks)) >= 2
    assert chunks[-1]["stopReason"] == "stop"


def test_stored_file_url_is_read_from_disk(monkeypatch, tmp_path: Path) -> None:
    llm = load_service_module("backend/app/llm.py")
    key = "11111111-1111-1111-1111-111111111111/plan.pdf"
    stored = tmp_path / key
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"%PDF-stored")
    monkeypatch.setattr(llm, "FILES_DIR", str(tmp_path))
    llm._DOC_TEXT_CACHE.clear()

    seen: dict[str, str] = {}

    def capture(name, media_type, data):
        seen["data"] = data
        return "保存済み本文"

    monkeypatch.setattr(llm, "extract_doc_text_full", capture)

    text = llm._extract_one_doc(
        "plan.pdf",
        "application/pdf",
        {"type": "s3", "mediaType": "application/pdf", "data": f"/api/files/{key}"},
    )
    assert text == "保存済み本文"
    assert base64.b64decode(seen["data"]) == b"%PDF-stored"

    seen.clear()
    again = llm._extract_one_doc(
        "plan.pdf",
        "application/pdf",
        {"type": "s3", "mediaType": "application/pdf", "data": f"/api/files/{key}"},
    )
    assert again == "保存済み本文"
    assert seen == {}
