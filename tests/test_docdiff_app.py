"""文書比較 API。ファイルは利用者と棟で分ける。"""

from __future__ import annotations

import io

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook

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
    monkeypatch.setenv("DOC_DIFF_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DOC_DIFF_DB_PATH", str(tmp_path / "docdiff.db"))
    monkeypatch.setenv("INTERNAL_SIGNING_SECRET", "")
    monkeypatch.setenv("RAG_API_KEY", "k")
    module = load_service_module("docdiff-app/app/main.py")
    return TestClient(module.app)


def test_compare_export_and_isolate_owners(tmp_path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    created = client.post("/comparisons", headers=HEADERS, json={"title": "規程の新旧"})
    assert created.status_code == 200, created.text
    comparison_id = created.json()["id"]
    assert created.json()["compared"] is False
    assert created.json()["title"] == "規程の新旧"

    renamed = client.patch(
        f"/comparisons/{comparison_id}",
        headers=HEADERS,
        json={"title": "規程の新旧（改訂）"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "規程の新旧（改訂）"

    response = client.post(
        f"/comparisons/{comparison_id}/run",
        headers=HEADERS,
        files={
            "old": ("old.docx", _docx("原案は担当課が作成する。"), "application/octet-stream"),
            "new": ("new.docx", _docx("原案は企画課が作成する。"), "application/octet-stream"),
        },
        data={"ignoreNumbering": "1", "wordRevisions": "accepted", "includeChrome": "0"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["counts"]["change"] == 1
    assert body["title"] == "規程の新旧（改訂）"

    stored = client.get(f"/comparisons/{comparison_id}/files/old", headers=HEADERS)
    assert stored.status_code == 200
    assert stored.content[:2] == b"PK"
    assert "filename*=" in stored.headers["content-disposition"]

    listed = client.get("/comparisons", headers=HEADERS)
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == comparison_id
    assert listed.json()[0]["title"] == "規程の新旧（改訂）"
    assert listed.json()[0]["counts"]["change"] == 1
    other_list = dict(HEADERS)
    other_list["x-user-id"] = "user-b"
    assert client.get("/comparisons", headers=other_list).json() == []

    exported = client.get(f"/comparisons/{comparison_id}/export", headers=HEADERS)
    assert exported.status_code == 200
    assert exported.content[:2] == b"PK"
    diff_id = body["diffs"][0]["id"]
    saved = client.patch(
        f"/comparisons/{comparison_id}/release",
        headers=HEADERS,
        json={
            "oldVersion": "1.0",
            "newVersion": "1.1",
            "revisedOn": "2026-12-17",
            "decisions": [{"id": diff_id, "adopted": False}],
        },
    )
    assert saved.status_code == 200
    assert saved.json()["release"]["newVersion"] == "1.1"
    assert saved.json()["diffs"][0]["adopted"] is False
    before = load_workbook(io.BytesIO(exported.content)).active
    assert not before["B4"].value
    kept = client.get(f"/comparisons/{comparison_id}/export", headers=HEADERS)
    sheet = load_workbook(io.BytesIO(kept.content)).active
    assert sheet["B4"].value == "1.0"
    assert sheet["B5"].value == "1.1"
    assert list(sheet.iter_rows(min_row=9, values_only=True)) == []
    bad_date = client.patch(
        f"/comparisons/{comparison_id}/release",
        headers=HEADERS,
        json={"revisedOn": "12/17"},
    )
    assert bad_date.status_code == 400

    other = dict(HEADERS)
    other["x-user-id"] = "user-b"
    hidden = client.get(f"/comparisons/{comparison_id}", headers=other)
    assert hidden.status_code == 404

    rerun = client.post(
        f"/comparisons/{comparison_id}/rerun",
        headers=HEADERS,
        json={"ignoreNumbering": False, "wordRevisions": "accepted", "includeChrome": False},
    )
    assert rerun.status_code == 200
    assert rerun.json()["options"]["ignoreNumbering"] is False
    assert rerun.json()["release"]["newVersion"] == "1.1"
    assert "adopted" not in rerun.json()["diffs"][0]


def test_word_picture_is_served(tmp_path, monkeypatch) -> None:
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
        + chunk(b"IEND", b"")
    )
    document = Document()
    document.add_paragraph("前の文です。")
    document.add_picture(io.BytesIO(png))
    document.add_paragraph("後の文です。")
    buffer = io.BytesIO()
    document.save(buffer)
    client = _client(tmp_path, monkeypatch)
    created = client.post("/comparisons", headers=HEADERS, json={"title": "図"})
    comparison_id = created.json()["id"]
    response = client.post(
        f"/comparisons/{comparison_id}/run",
        headers=HEADERS,
        files={
            "old": ("old.docx", buffer.getvalue(), "application/octet-stream"),
            "new": ("new.docx", _docx("後の文です。"), "application/octet-stream"),
        },
    )
    assert response.status_code == 200, response.text
    picture = next(block for block in response.json()["oldBlocks"] if block["text"] == "［画像］")
    assert picture["images"] == [0]
    image = client.get(f"/comparisons/{comparison_id}/images/old/0", headers=HEADERS)
    assert image.status_code == 200
    assert image.content.startswith(b"\x89PNG")
    assert image.headers["content-type"].startswith("image/png")


def test_judge_labels_a_diff_and_does_not_repeat(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DOC_DIFF_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DOC_DIFF_DB_PATH", str(tmp_path / "docdiff.db"))
    monkeypatch.setenv("INTERNAL_SIGNING_SECRET", "")
    monkeypatch.setenv("RAG_API_KEY", "k")
    monkeypatch.setenv("DOC_DIFF_JUDGE_MODEL", "test-model")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://llm.invalid/v1")
    module = load_service_module("docdiff-app/app/main.py")
    calls = {"n": 0}

    def fake(**_kwargs: object) -> dict[str, str]:
        calls["n"] += 1
        return {"label": "意味が変わっている", "note": "担当が違います。"}

    monkeypatch.setattr(module.store.judge, "classify", fake)
    assert module.store.judge.parse_judgment('{"label":"意味は同じ","note":"表記のみ"}') == {
        "label": "意味は同じ",
        "note": "表記のみ",
    }
    assert module.store.judge.parse_judgment('{"label":"保留"}') is None
    client = TestClient(module.app)
    created = client.post("/comparisons", headers=HEADERS, json={"title": "判定"})
    comparison_id = created.json()["id"]
    ran = client.post(
        f"/comparisons/{comparison_id}/run",
        headers=HEADERS,
        files={
            "old": ("old.docx", _docx("原案は担当課が作成する。"), "application/octet-stream"),
            "new": ("new.docx", _docx("原案は企画課が作成する。"), "application/octet-stream"),
        },
    )
    assert ran.status_code == 200, ran.text
    judged = client.post(f"/comparisons/{comparison_id}/judge", headers=HEADERS)
    assert judged.status_code == 200, judged.text
    body = judged.json()
    assert body["judge"]["remaining"] == 0
    assert body["diffs"][0]["judgment"]["label"] == "意味が変わっている"
    assert calls["n"] == 1
    again = client.post(f"/comparisons/{comparison_id}/judge", headers=HEADERS)
    assert again.status_code == 200
    assert calls["n"] == 1


def test_nearby_deletes_and_inserts_form_one_bundle(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DOC_DIFF_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DOC_DIFF_DB_PATH", str(tmp_path / "docdiff.db"))
    monkeypatch.setenv("INTERNAL_SIGNING_SECRET", "")
    monkeypatch.setenv("RAG_API_KEY", "k")
    module = load_service_module("docdiff-app/app/main.py")
    items = [
        {"kind": "delete", "index": 58, "side_count": 61, "text": "代表は川口です。"},
        {"kind": "delete", "index": 59, "side_count": 61, "text": "メールは hiro@example.com です。"},
        {"kind": "delete", "index": 60, "side_count": 61, "text": "ウェブは https://example.com です。"},
        {"kind": "insert", "index": 10, "side_count": 61, "text": "別の章の追記です。"},
        {"kind": "insert", "index": 58, "side_count": 61, "text": "代表は川口です。"},
        {
            "kind": "insert",
            "index": 59,
            "side_count": 61,
            "text": "メールは hiro@example.com です。ウェブは https://example.com です。",
        },
    ]
    bundles = module.store.judge.related_bundles(items)
    assert len(bundles) == 1
    assert sum(item["kind"] == "delete" for item in bundles[0]) == 3
    assert sum(item["kind"] == "insert" for item in bundles[0]) == 2
    apart = [
        {"kind": "delete", "index": 3, "side_count": 10, "text": "金額は100万円です。"},
        {"kind": "insert", "index": 3, "side_count": 10, "text": "提出期限は金曜日です。"},
    ]
    assert module.store.judge.related_bundles(apart) == []


def test_word_page_image_is_served(tmp_path, monkeypatch) -> None:
    import docdiff
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas

    pdfmetrics.registerFont(UnicodeCIDFont("HeiseiKakuGo-W5"))
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setFont("HeiseiKakuGo-W5", 12)
    pdf.drawString(72, A4[1] - 80, "原案は担当課が作成する。")
    pdf.save()
    monkeypatch.setattr(docdiff, "docx_to_pdf", lambda _raw: buffer.getvalue())

    client = _client(tmp_path, monkeypatch)
    created = client.post("/comparisons", headers=HEADERS, json={"title": "ページ"})
    comparison_id = created.json()["id"]
    ran = client.post(
        f"/comparisons/{comparison_id}/run",
        headers=HEADERS,
        files={
            "old": ("old.docx", _docx("原案は担当課が作成する。"), "application/octet-stream"),
            "new": ("new.pdf", buffer.getvalue(), "application/pdf"),
        },
    )
    assert ran.status_code == 200, ran.text
    body = ran.json()
    assert body["oldPageCount"] == 1
    assert body["oldBlocks"][0]["page"] == 1
    assert body["warnings"] == []
    image = client.get(f"/comparisons/{comparison_id}/pages/old/1", headers=HEADERS)
    assert image.status_code == 200
    assert image.content.startswith(b"\x89PNG")
