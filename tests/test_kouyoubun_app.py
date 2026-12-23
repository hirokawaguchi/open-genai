"""公用文点検 API。案件は利用者と棟で分ける。本文は一覧に出さない。"""

from __future__ import annotations

import io

from docx import Document
from fastapi.testclient import TestClient

from conftest import load_service_module

HEADERS = {
    "x-api-key": "k",
    "x-user-id": "user-a",
    "x-user-groups": "UserGroup",
    "x-scope": "tenant-a",
    "x-user-tags": "",
}


def _docx(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("KOYOUBUN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KOYOUBUN_DB_PATH", str(tmp_path / "kouyoubun.db"))
    monkeypatch.setenv("INTERNAL_SIGNING_SECRET", "")
    monkeypatch.setenv("RAG_API_KEY", "k")
    module = load_service_module("kouyoubun-app/app/main.py")
    return TestClient(module.app)


def test_inspect_fix_and_isolate_owners(tmp_path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    created = client.post("/cases", headers=HEADERS, json={"title": "通知案"})
    assert created.status_code == 200, created.text
    case_id = created.json()["id"]
    assert created.json()["title"] == "通知案"
    assert created.json()["inspected"] is False

    saved = client.put(
        f"/cases/{case_id}/source",
        headers=HEADERS,
        json={"text": "申請して下さい。期限は3ヶ月です。", "sourceName": "貼り付け"},
    )
    assert saved.status_code == 200, saved.text
    assert "下さい" in saved.json()["sourceText"]

    inspected = client.post(
        f"/cases/{case_id}/inspect",
        headers=HEADERS,
        json={"profile": "standard", "noKanji": False, "kind": "normal"},
    )
    assert inspected.status_code == 200, inspected.text
    findings = inspected.json()["inspect"]["findings"]
    texts = {item["text"] for item in findings}
    assert any("下さい" in text or "3ヶ月" in text for text in texts)
    assert inspected.json()["summary"]["必須"] >= 1

    listed = client.get("/cases", headers=HEADERS)
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == case_id
    assert "sourceText" not in listed.json()[0]

    other = dict(HEADERS)
    other["x-user-id"] = "user-b"
    hidden = client.get(f"/cases/{case_id}", headers=other)
    assert hidden.status_code == 404
    other_list = client.get("/cases", headers=other)
    assert other_list.json() == []

    fixed = client.post(f"/cases/{case_id}/fix", headers=HEADERS)
    assert fixed.status_code == 200, fixed.text
    body = fixed.json()["fix"]["fixed"]
    assert "ください" in body
    assert "3か月" in body
    assert "下さい" not in body

    download = client.get(f"/cases/{case_id}/files/fixed", headers=HEADERS)
    assert download.status_code == 200
    assert "3か月" in download.content.decode("utf-8")


def test_docx_extract_and_auth(tmp_path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    denied = client.get("/config")
    assert denied.status_code == 401

    created = client.post("/cases", headers=HEADERS, json={"title": "Word"})
    case_id = created.json()["id"]
    uploaded = client.put(
        f"/cases/{case_id}/source",
        headers=HEADERS,
        files={"file": ("notice.docx", _docx("資料を提出して下さい。"), "application/octet-stream")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert "下さい" in uploaded.json()["sourceText"]
    assert uploaded.json()["sourceName"] == "notice.docx"

    source = client.get(f"/cases/{case_id}/files/source", headers=HEADERS)
    assert source.status_code == 200
    assert source.content[:2] == b"PK"


def test_rejects_empty_and_unknown_file(tmp_path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    created = client.post("/cases", headers=HEADERS, json={"title": "空"})
    case_id = created.json()["id"]
    empty = client.put(
        f"/cases/{case_id}/source",
        headers=HEADERS,
        json={"text": "   "},
    )
    assert empty.status_code == 400
    unknown = client.put(
        f"/cases/{case_id}/source",
        headers=HEADERS,
        files={"file": ("sheet.xlsx", b"not-excel", "application/octet-stream")},
    )
    assert unknown.status_code == 400
