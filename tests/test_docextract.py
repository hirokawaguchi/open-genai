from __future__ import annotations

import base64
import io

import pytest
from pypdf import PdfWriter

import docextract


def test_strip_base64_prefix_removes_data_uri() -> None:
    raw = base64.b64encode(b"hello").decode("ascii")
    assert docextract.strip_base64_prefix(f"data:text/plain;base64,{raw}") == raw


def test_b64_to_bytes_decodes_payload() -> None:
    raw = base64.b64encode(b"sample").decode("ascii")
    assert docextract.b64_to_bytes(raw) == b"sample"


def test_extract_doc_text_from_plain_text() -> None:
    payload = base64.b64encode("hello world".encode()).decode("ascii")
    assert docextract.extract_doc_text("note.txt", "text/plain", payload) == "hello world"


def test_decode_text_bytes_prefers_utf8() -> None:
    text = "戦略ロードマップと優先計画 2026"
    assert docextract.decode_text_bytes(text.encode("utf-8")) == text


def test_decode_text_bytes_cp932() -> None:
    """Shift_JIS/CP932 の業務テキストを文字化けさせない。"""
    text = "令和８年度　ＡＩ・ＤＸ推進の重点方針（案）"
    raw = text.encode("cp932")
    # 旧実装（utf-8 ignore）では読めないことを確認したうえで新実装を検証
    assert raw.decode("utf-8", "ignore") != text
    assert docextract.decode_text_bytes(raw) == text


def test_extract_doc_text_from_cp932_txt() -> None:
    text = "この資料は政策優先度のアウトラインです。"
    payload = base64.b64encode(text.encode("cp932")).decode("ascii")
    assert docextract.extract_doc_text("outline.txt", "text/plain", payload) == text


def test_extract_doc_pages_from_cp932_txt() -> None:
    text = "ナレッジ登録経路でも CP932 を正しく読む。"
    payload = base64.b64encode(text.encode("cp932")).decode("ascii")
    pages = docextract.extract_doc_pages("outline.txt", "text/plain", payload)
    assert "".join(p["text"] for p in pages) == text


def test_extract_doc_text_from_pdf() -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    buf = io.BytesIO()
    writer.write(buf)
    payload = base64.b64encode(buf.getvalue()).decode("ascii")
    result = docextract.extract_doc_text("doc.pdf", "application/pdf", payload)
    assert result is not None
    assert "doc.pdf" in result


def test_extract_doc_text_truncates_long_content(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docextract, "MAX_DOC_CHARS", 10)
    payload = base64.b64encode("01234567890123456789".encode()).decode("ascii")
    result = docextract.extract_doc_text("long.txt", "text/plain", payload)
    assert result is not None
    assert result.endswith("…(以下省略)")
    assert len(result) <= 10 + len("\n…(以下省略)")


def test_extract_doc_text_full_does_not_truncate_at_30k(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """チャット経路の全文抽出は MAX_DOC_CHARS(30k) で切らない。"""
    monkeypatch.setattr(docextract, "MAX_DOC_CHARS", 10)
    body = "あ" * 40000
    payload = base64.b64encode(body.encode()).decode("ascii")
    result = docextract.extract_doc_text_full("big.txt", "text/plain", payload)
    assert result == body
    assert "以下省略" not in result


def test_extract_doc_text_full_hard_cap_is_explicit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ハード上限超過時は黙って捨てず、明示注記を付ける。"""
    monkeypatch.setattr(docextract, "MAX_CHAT_DOC_CHARS", 100)
    body = "x" * 500
    payload = base64.b64encode(body.encode()).decode("ascii")
    result = docextract.extract_doc_text_full("big.txt", "text/plain", payload)
    assert result is not None
    assert result.startswith("x" * 100)
    assert "以降を省略" in result
    assert "big.txt" in result


def test_extract_doc_pages_keeps_full_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """構造化経路は MAX_DOC_CHARS で切り捨てない。"""
    monkeypatch.setattr(docextract, "MAX_DOC_CHARS", 10)
    monkeypatch.setattr(docextract, "SYNTHETIC_PAGE_CHARS", 100)
    body = "あ" * 250
    payload = base64.b64encode(body.encode()).decode("ascii")
    pages = docextract.extract_doc_pages("long.txt", "text/plain", payload)
    joined = "".join(p["text"] for p in pages)
    assert joined == body
    assert len(pages) >= 3


def test_extract_doc_pages_rejects_too_many_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docextract, "MAX_DOC_PAGES", 2)
    monkeypatch.setattr(docextract, "SYNTHETIC_PAGE_CHARS", 10)
    payload = base64.b64encode(("x" * 50).encode()).decode("ascii")
    with pytest.raises(docextract.DocExtractError):
        docextract.extract_doc_pages("long.txt", "text/plain", payload)


def test_extract_doc_pages_blank_pdf_raises() -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    buf = io.BytesIO()
    writer.write(buf)
    payload = base64.b64encode(buf.getvalue()).decode("ascii")
    with pytest.raises(docextract.DocExtractError):
        docextract.extract_doc_pages("doc.pdf", "application/pdf", payload)


def test_pdf_page_over_budget_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext

    from pypdf.errors import LimitReachedError

    class Page:
        def __init__(self, text: str | None = None, fail: bool = False) -> None:
            self._text = text
            self._fail = fail

        def extract_text(self) -> str | None:
            if self._fail:
                raise LimitReachedError("Reached maximum number of tokens per stream.")
            return self._text

    class Reader:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.pages = [Page("残る本文"), Page(fail=True)]

    monkeypatch.setattr("pypdf.PdfReader", Reader)
    monkeypatch.setattr("pypdf.apply_configuration", lambda **_kwargs: nullcontext())
    payload = base64.b64encode(b"%PDF-1.4").decode("ascii")
    pages = docextract.extract_doc_pages("mixed.pdf", "application/pdf", payload)
    assert pages[0]["text"] == "残る本文"
    assert "読み飛ばしました" in pages[1]["text"]
    text = docextract.extract_doc_text_full("mixed.pdf", "application/pdf", payload)
    assert text is not None
    assert "残る本文" in text
    assert "読み飛ばしました" in text


def test_empty_user_password_pdf_is_readable() -> None:
    pytest.importorskip("cryptography")
    from pypdf import PdfReader

    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt(user_password="", owner_password="owner-secret")
    buf = io.BytesIO()
    writer.write(buf)
    raw = buf.getvalue()
    opened = PdfReader(io.BytesIO(raw))
    assert opened.is_encrypted
    payload = base64.b64encode(raw).decode("ascii")
    with pytest.raises(docextract.DocExtractError, match="テキストを抽出できませんでした"):
        docextract.extract_doc_pages("sealed.pdf", "application/pdf", payload)
