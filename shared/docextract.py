"""添付ドキュメントのテキスト抽出（backend / rag-app 共通モジュール）。

ローカル LLM は PDF/Word/Excel 等を直接読めないため、テキストへ抽出して
プロンプトや RAG の知識ベースに流し込むための共通関数を提供する。

依存: pypdf / python-docx / openpyxl / python-pptx / xlrd / olefile
（各サービスの requirements に含める）。
"""

from __future__ import annotations

import base64
import io
import os
from typing import Any

# 抽出テキストの最大長（コンテキスト肥大を防ぐ）。ベクトル RAG / 簡易登録向け。
# 構造化索引では使わず、extract_doc_pages() を用いること。
MAX_DOC_CHARS = int(os.environ.get("MAX_DOC_CHARS", "30000"))

# チャット添付の全文抽出（その場マップリデュース）用のハード上限。
# 30k で黙って切らず、これを超えた場合のみ明示注記を付けて先頭を保持する。
MAX_CHAT_DOC_CHARS = int(os.environ.get("MAX_CHAT_DOC_CHARS", "500000"))

# 構造化取込のハード上限（黙って切らずエラーにする）
MAX_DOC_PAGES = int(os.environ.get("MAX_DOC_PAGES", "200"))
MAX_DOC_BYTES = int(os.environ.get("MAX_DOC_BYTES", str(100 * 1024 * 1024)))
# ページ内容の解析予算。pypdf の既定（200万）を超える図面混じりの PDF がある。
# 無制限にはせず、これを超えたページだけ読み飛ばす。
PDF_STREAM_PARSE_BUDGET = int(os.environ.get("PDF_STREAM_PARSE_BUDGET", "20000000"))
# 非 PDF を合成ページに分割するときの目安文字数
SYNTHETIC_PAGE_CHARS = int(os.environ.get("SYNTHETIC_PAGE_CHARS", "3000"))


class DocExtractError(Exception):
    """構造化取込で上限超過など、黙って切り捨てできない失敗。"""

# UI の accept などに使える対応拡張子
SUPPORTED_DOC_EXTS = (
    ".pdf",
    ".docx",
    ".doc",
    ".xlsx",
    ".xls",
    ".pptx",
    ".ppt",
    ".txt",
    ".md",
    ".csv",
    ".tsv",
    ".html",
    ".htm",
    ".json",
    ".log",
)


def strip_base64_prefix(data: str) -> str:
    """`data:application/pdf;base64,xxxx` のような prefix を除去する。"""
    if data.startswith("data:"):
        comma = data.find(",")
        if comma != -1:
            return data[comma + 1 :]
    return data


def b64_to_bytes(data: str) -> bytes:
    return base64.b64decode(strip_base64_prefix(data))


def _score_decoded_text(text: str) -> float:
    """文字コード候補の尤もらしさ。日本語文書向けに CJK を加点する。"""
    if not text:
        return -1.0
    sample = text if len(text) <= 8000 else text[:8000]
    cjk = 0
    replacement = 0
    controls = 0
    for ch in sample:
        o = ord(ch)
        if ch == "\ufffd":
            replacement += 1
        elif (
            0x3040 <= o <= 0x30FF  # ひらがな・カタカナ
            or 0x4E00 <= o <= 0x9FFF  # CJK
            or 0xFF66 <= o <= 0xFF9D  # 半角カナ
            or 0x3000 <= o <= 0x303F  # 句読点など
        ):
            cjk += 1
        elif o < 32 and ch not in "\t\n\r":
            controls += 1
    # 置換文字・制御文字は強く減点。同点なら呼び出し側で utf-8 を優先する。
    return float(cjk * 3 - replacement * 50 - controls * 5)


def decode_text_bytes(raw: bytes) -> str:
    """テキストバイト列を UTF-8 / CP932 等から自動判定してデコードする。

    役所・業務系の .txt は Shift_JIS (CP932) が多く、UTF-8 固定だと文字化けする。
    BOM があればそれに従う。UTF-8 として厳密に読めればそれを優先し、
    失敗した場合のみ CP932 / EUC-JP 等をスコア比較する。
    """
    if not raw:
        return ""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if raw.startswith(b"\xff\xfe"):
        return raw.decode("utf-16-le")
    if raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16-be")

    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass

    best_text: str | None = None
    best_score = float("-inf")
    for enc in ("cp932", "euc_jp", "iso-2022-jp"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        score = _score_decoded_text(text)
        if best_text is None or score > best_score:
            best_score = score
            best_text = text

    if best_text is not None:
        return best_text

    return raw.decode("utf-8", "replace")


def _docx_extract_text(raw: bytes) -> str:
    """docx から本文段落・表・ヘッダー/フッターを本文順に抽出する。

    python-docx の `document.paragraphs` は本文段落しか返さないため、表
    （テーブル）やテキストボックスに内容を持つ「様式」テンプレでは抽出漏れが
    起きる。ここでは本文ブロックを段落/表の順に走査し、表はセル単位（ネスト表も
    再帰）で拾う。ヘッダー/フッターも補足し、段落・表で何も取れないときのみ
    テキストボックス等を w:t 走査でフォールバック回収する。
    """
    import docx
    from docx.document import Document as _DocumentClass
    from docx.oxml.ns import qn
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table, _Cell
    from docx.text.paragraph import Paragraph

    d = docx.Document(io.BytesIO(raw))

    def iter_block_items(parent: Any):
        if isinstance(parent, _DocumentClass):
            parent_elm = parent.element.body
        elif isinstance(parent, _Cell):
            parent_elm = parent._tc
        else:
            return
        for child in parent_elm.iterchildren():
            if isinstance(child, CT_P):
                yield Paragraph(child, parent)
            elif isinstance(child, CT_Tbl):
                yield Table(child, parent)

    def block_lines(container: Any) -> list[str]:
        lines: list[str] = []
        for block in iter_block_items(container):
            if isinstance(block, Paragraph):
                if block.text and block.text.strip():
                    lines.append(block.text)
            else:  # Table
                for row in block.rows:
                    cells: list[str] = []
                    prev: str | None = None
                    for cell in row.cells:
                        # 横結合セルは同一セルが繰り返されるため直前と同じ内容は畳む
                        val = " ".join(block_lines(cell)).strip()
                        if val and val != prev:
                            cells.append(val)
                        prev = val
                    line = "\t".join(cells)
                    if line.strip():
                        lines.append(line)
        return lines

    lines = block_lines(d)

    # ヘッダー / フッター（様式ではラベルが入ることがある）
    for section in d.sections:
        for hf in (section.header, section.footer):
            try:
                for p in hf.paragraphs:
                    if p.text and p.text.strip():
                        lines.append(p.text)
            except Exception:  # noqa: BLE001
                pass

    text = "\n".join(lines).strip()

    # 段落・表で何も取れない場合はテキストボックス等を w:t 走査でフォールバック
    if not text:
        parts = [t.text for t in d.element.iter(qn("w:t")) if t.text]
        text = "".join(parts).strip()
    return text


def _xlsx_text(raw: bytes) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    lines: list[str] = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            lines.append("\t".join("" if c is None else str(c) for c in row))
    return "\n".join(lines)


def _xls_text(raw: bytes) -> str:
    import xlrd

    book = xlrd.open_workbook(file_contents=raw)
    lines: list[str] = []
    for sheet in book.sheets():
        for r in range(sheet.nrows):
            lines.append("\t".join("" if c is None else str(c) for c in sheet.row_values(r)))
    return "\n".join(lines)


def _pptx_text(raw: bytes) -> str:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(raw))
    parts: list[str] = []
    for i, slide in enumerate(prs.slides, 1):
        texts: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                text = (shape.text or "").strip()
                if text:
                    texts.append(text)
        if texts:
            parts.append(f"# スライド {i}\n" + "\n".join(texts))
    return "\n\n".join(parts)


def _ole_text(raw: bytes) -> str:
    import olefile

    bio = io.BytesIO(raw)
    if not olefile.isOleFile(bio):
        return ""
    ole = olefile.OleFileIO(bio)
    chunks: list[str] = []
    try:
        for entry in ole.listdir():
            try:
                data = ole.openstream(entry).read()
            except Exception:  # noqa: BLE001
                continue
            for enc in ("utf-16le", "cp932", "utf-8"):
                try:
                    text = data.decode(enc, errors="ignore")
                except Exception:  # noqa: BLE001
                    continue
                cleaned = "".join(ch if ch.isprintable() or ch in "\n\t　" else " " for ch in text)
                cleaned = "\n".join(ln.strip() for ln in cleaned.splitlines() if ln.strip())
                if _score_decoded_text(cleaned) > 8:
                    chunks.append(cleaned)
                    break
    finally:
        ole.close()
    return "\n\n".join(chunks)


_TEXT_EXTS = ("txt", "md", "csv", "tsv", "html", "htm", "json", "log")


def _document_text(ext: str, mt: str, raw: bytes) -> str | None:
    if ext == "docx" or "wordprocessingml" in mt:
        return _docx_extract_text(raw)
    if ext == "xlsx" or "spreadsheetml" in mt:
        return _xlsx_text(raw)
    if ext == "pptx" or "presentationml" in mt:
        return _pptx_text(raw)
    if ext == "xls" or mt in ("application/vnd.ms-excel", "application/excel"):
        try:
            return _xls_text(raw)
        except Exception:  # noqa: BLE001
            return _ole_text(raw)
    if ext in ("doc", "ppt") or mt in (
        "application/msword",
        "application/vnd.ms-powerpoint",
    ):
        return _ole_text(raw)
    if ext in _TEXT_EXTS or mt.startswith("text/"):
        return decode_text_bytes(raw)
    return None


def _pdf_failure_message(exc: BaseException) -> str:
    """パスワード付きや保護 PDF を、利用者に分かる文言へ寄せる。"""
    name = type(exc).__name__
    text = str(exc)
    if "cryptography" in text:
        return "保護されたPDFを読むための部品が不足しています"
    if "Password" in name or "password" in text.lower() or "decrypt" in text.lower():
        return "このPDFにはパスワードが必要です"
    return text


def _pdf_skip_note(name: str, skipped: list[int]) -> str:
    if not skipped:
        return ""
    shown = ", ".join(str(n) for n in skipped[:8])
    extra = f" ほか{len(skipped) - 8}ページ" if len(skipped) > 8 else ""
    return f"{name} の {shown}{extra} ページは内容が複雑なため読み飛ばしました"


def _read_pdf_pages(
    raw: bytes, *, enforce_page_cap: bool = False
) -> tuple[list[dict[str, Any]], list[int]]:
    """PDF をページ単位で読む。解析予算を超えたページは空にして番号を返す。

    ページ数の上限はナレッジ登録だけに掛ける。チャットの全文抽出は掛けない。
    """
    from pypdf import PdfReader, apply_configuration
    from pypdf.errors import LimitReachedError

    with apply_configuration(stream_parsing_work_maximum_count=PDF_STREAM_PARSE_BUDGET):
        reader = PdfReader(io.BytesIO(raw))
        page_count = len(reader.pages)
        if enforce_page_cap and page_count > MAX_DOC_PAGES:
            raise DocExtractError(
                f"ページ数が上限（{MAX_DOC_PAGES}）を超えています（{page_count} ページ）"
            )
        pages: list[dict[str, Any]] = []
        skipped: list[int] = []
        for i, page in enumerate(reader.pages, start=1):
            try:
                text = (page.extract_text() or "").strip()
            except LimitReachedError:
                skipped.append(i)
                text = ""
            pages.append({"page": i, "text": text})
    return pages, skipped


def _pdf_text(name: str, raw: bytes) -> str:
    pages, skipped = _read_pdf_pages(raw)
    text = "\n".join(p["text"] for p in pages if p["text"])
    note = _pdf_skip_note(name, skipped)
    if note:
        text = f"{text}\n\n（{note}）".strip()
    return text


def _extract_raw_text(
    name: str, media_type: str, b64: str
) -> tuple[str | None, str | None]:
    """フォーマット判定して生テキストを抽出する（切り捨てなし）。

    戻り値 `(text, error)`:
    - 対応外・base64 復号失敗 → `(None, None)`
    - 抽出中の例外 → `(None, "…失敗しました")`（呼び出し側でそのまま返せる文言）
    - 成功 → `(text, None)`
    """
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    mt = media_type or ""
    try:
        raw = b64_to_bytes(b64)
    except Exception:  # noqa: BLE001
        return None, None

    try:
        if ext == "pdf" or mt == "application/pdf":
            text = _pdf_text(name, raw)
        else:
            text = _document_text(ext, mt, raw)
            if text is None:
                return None, None
    except DocExtractError as e:
        return None, f"(添付ファイル {name} のテキスト抽出に失敗しました: {e})"
    except Exception as e:  # noqa: BLE001
        return None, (
            f"(添付ファイル {name} のテキスト抽出に失敗しました: {_pdf_failure_message(e)})"
        )

    return (text or ""), None


def extract_doc_text(name: str, media_type: str, b64: str) -> str | None:
    """添付ドキュメント(PDF/Word/Excel/テキスト)からテキストを抽出する。

    ベクトル RAG 簡易登録など従来経路向け。`MAX_DOC_CHARS` で切り捨てる。
    対応外（レガシー .doc/.xls 等）は None を返す。
    """
    text, error = _extract_raw_text(name, media_type, b64)
    if error is not None:
        return error
    if text is None:
        return None
    text = text.strip()
    if not text:
        return f"(添付ファイル {name} からテキストを抽出できませんでした)"
    if len(text) > MAX_DOC_CHARS:
        text = text[:MAX_DOC_CHARS] + "\n…(以下省略)"
    return text


def extract_doc_text_full(
    name: str, media_type: str, b64: str, *, max_chars: int | None = None
) -> str | None:
    """チャット添付向けの全文抽出（30k のサイレント切り捨てを行わない）。

    その場マップリデュースで扱うため、`MAX_DOC_CHARS` は適用しない。
    安全弁として `MAX_CHAT_DOC_CHARS`（既定 500,000）を超えた場合のみ、
    黙って捨てずに明示注記を付けて先頭を保持する。
    対応外（レガシー .doc/.xls 等）は None を返す。
    """
    text, error = _extract_raw_text(name, media_type, b64)
    if error is not None:
        return error
    if text is None:
        return None
    text = text.strip()
    if not text:
        return f"(添付ファイル {name} からテキストを抽出できませんでした)"
    cap = MAX_CHAT_DOC_CHARS if max_chars is None else max_chars
    if cap and cap > 0 and len(text) > cap:
        text = (
            text[:cap]
            + f"\n\n…（{name} は {cap} 文字を超えたため以降を省略しました。"
            "全文を対象にするにはナレッジ登録をご利用ください）"
        )
    return text


def _split_synthetic_pages(text: str) -> list[dict[str, Any]]:
    """非 PDF 向けに全文を保持したまま合成ページへ分割する。"""
    text = (text or "").strip()
    if not text:
        return []
    size = max(1, SYNTHETIC_PAGE_CHARS)
    pages: list[dict[str, Any]] = []
    start = 0
    page_no = 1
    while start < len(text):
        pages.append({"page": page_no, "text": text[start : start + size]})
        start += size
        page_no += 1
    return pages


def text_to_pages(text: str) -> list[dict[str, Any]]:
    """プレーンテキストを合成ページへ分割する（URL／簡易登録の全文保存用）。"""
    return _split_synthetic_pages(text)


def extract_doc_pages(name: str, media_type: str, b64: str) -> list[dict[str, Any]]:
    """構造化索引向けにページ単位で全文抽出する（MAX_DOC_CHARS は適用しない）。

    戻り値: [{"page": 1, "text": "..."}, ...]（page は 1 始まり）
    上限超過時は DocExtractError。対応外形式は空リスト。
    """
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    mt = media_type or ""
    try:
        raw = b64_to_bytes(b64)
    except Exception as e:  # noqa: BLE001
        raise DocExtractError(f"base64 の復号に失敗しました: {e}") from e

    if len(raw) > MAX_DOC_BYTES:
        raise DocExtractError(
            f"ファイルサイズが上限（{MAX_DOC_BYTES} bytes）を超えています"
        )

    try:
        if ext == "pdf" or mt == "application/pdf":
            pages, skipped = _read_pdf_pages(raw, enforce_page_cap=True)
            if skipped:
                note = _pdf_skip_note(name, skipped)
                for page in pages:
                    if page["page"] == skipped[0] and not page["text"]:
                        page["text"] = f"（{note}）"
                        break
            if not any(p["text"] for p in pages):
                raise DocExtractError(
                    f"添付ファイル {name} からテキストを抽出できませんでした"
                )
            return pages

        # 非 PDF は MAX_DOC_CHARS を通さず全文抽出し、合成ページに分割する
        extracted = _document_text(ext, mt, raw)
        if extracted is None:
            return []
        text = extracted.strip()
        if not text:
            raise DocExtractError(
                f"添付ファイル {name} からテキストを抽出できませんでした"
            )
        pages = _split_synthetic_pages(text)
        if len(pages) > MAX_DOC_PAGES:
            raise DocExtractError(
                f"合成ページ数が上限（{MAX_DOC_PAGES}）を超えています"
                f"（{len(pages)} ページ相当）"
            )
        return pages
    except DocExtractError:
        raise
    except Exception as e:  # noqa: BLE001
        raise DocExtractError(
            f"添付ファイル {name} のテキスト抽出に失敗しました: {_pdf_failure_message(e)}"
        ) from e
