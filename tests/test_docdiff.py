"""文書比較。規程・仕様・表、PDF と Word の混在、修正履歴。"""

from __future__ import annotations

import io

import docdiff
from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from openpyxl import load_workbook
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

pdfmetrics.registerFont(UnicodeCIDFont("HeiseiKakuGo-W5"))
FONT = "HeiseiKakuGo-W5"


def _docx_bytes(build) -> bytes:
    document = Document()
    build(document)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _add_heading(document: Document, text: str, level: int = 1) -> None:
    document.add_heading(text, level=level)


def _regulation(change_body: str | None = None) -> bytes:
    def build(document: Document) -> None:
        _add_heading(document, "第1章 総則")
        document.add_paragraph("この規程は、文書の作成手続を定める。")
        _add_heading(document, "第2章 手続", level=2)
        document.add_paragraph(change_body or "原案は担当課が作成する。")
        document.add_paragraph("付録の説明です。")

    return _docx_bytes(build)


def _spec() -> bytes:
    def build(document: Document) -> None:
        _add_heading(document, "機能")
        document.add_paragraph("1. 新旧の文書を読み込む。")
        document.add_paragraph("2. 差分を一覧にする。")
        document.add_paragraph("3. 変更一覧を書き出す。")

    return _docx_bytes(build)


def _manual(cell: str = "100万円") -> bytes:
    def build(document: Document) -> None:
        _add_heading(document, "運用")
        table = document.add_table(rows=3, cols=2)
        values = [("項目", "内容"), ("期間", "1年"), ("金額", cell)]
        for row, pair in zip(table.rows, values):
            for cell_item, value in zip(row.cells, pair):
                cell_item.text = value
        document.add_paragraph("詳細は別紙による。")

    return _docx_bytes(build)


def _pdf(pages: list[list[tuple[str, int, float]]]) -> bytes:
    """pages: 各ページは (本文, フォントサイズ, ベースラインの上からの余白) 。余白は使わず行間で積む。"""
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    _height = A4[1]
    for lines in pages:
        y = _height - 80
        for text, size in lines:
            pdf.setFont(FONT, size)
            pdf.drawString(72, y, text)
            y -= size + 8
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _kinds(result: dict) -> list[str]:
    return [diff["kind"] for diff in result["diffs"]]


def test_regulation_wording_change_and_whitespace_is_equal() -> None:
    old = _regulation()
    changed = _regulation("原案は企画課が作成する。")
    result = docdiff.compare_documents("old.docx", old, "new.docx", changed)
    changes = [diff for diff in result["diffs"] if diff["kind"] == "change"]
    assert len(changes) == 1
    assert result["counts"]["change"] == 1
    assert result["counts"]["insert"] == 0
    spaced = _docx_bytes(
        lambda document: (
            _add_heading(document, "第1章 総則"),
            document.add_paragraph("この規程は、文書の作成手続を定める。"),
            _add_heading(document, "第2章 手続", level=2),
            document.add_paragraph("原案は担当課が作成する。 "),
            document.add_paragraph("付録の説明です。"),
        )
    )
    same = docdiff.compare_documents("old.docx", old, "space.docx", spaced)
    assert same["counts"] == {"change": 0, "insert": 0, "delete": 0, "move": 0}


def test_paragraph_move_is_hidden_from_default_export() -> None:
    old = _regulation()

    def build(document: Document) -> None:
        _add_heading(document, "第1章 総則")
        document.add_paragraph("この規程は、文書の作成手続を定める。")
        document.add_paragraph("付録の説明です。")
        _add_heading(document, "第2章 手続", level=2)
        document.add_paragraph("原案は担当課が作成する。")

    moved = _docx_bytes(build)
    result = docdiff.compare_documents("old.docx", old, "new.docx", moved)
    assert result["counts"]["move"] >= 1
    assert "move" in _kinds(result)
    result["title"] = "規程"
    result["release"] = {"oldVersion": "1.0", "newVersion": "1.1", "revisedOn": "2026-12-17"}
    sheet = load_workbook(io.BytesIO(docdiff.build_xlsx(result))).active
    assert sheet["A1"].value == "案件名"
    assert sheet["B1"].value == "規程"
    assert sheet["B2"].value == "old.docx"
    assert sheet["B4"].value == "1.0"
    assert sheet["B5"].value == "1.1"
    assert sheet["B6"].value == "2026-12-17"
    assert [cell.value for cell in sheet[8]] == ["番号", "箇所", "種別", "変更前", "変更後"]
    labels = [row[2] for row in sheet.iter_rows(min_row=9, values_only=True)]
    assert "移動" not in labels
    for diff in result["diffs"]:
        if diff["kind"] == "move":
            diff["adopted"] = True
        if diff["kind"] == "change":
            diff["judgment"] = {"label": "意味は同じ", "note": ""}
    kept = load_workbook(io.BytesIO(docdiff.build_xlsx(result))).active
    labels = [row[2] for row in kept.iter_rows(min_row=9, values_only=True)]
    assert "移動" in labels
    assert "変更" not in labels


def test_spec_numbering_only_change_is_ignored_by_default() -> None:
    old = _spec()

    def build(document: Document) -> None:
        _add_heading(document, "機能")
        document.add_paragraph("1. 新旧の文書を読み込む。")
        document.add_paragraph("4. 差分を一覧にする。")
        document.add_paragraph("5. 変更一覧を書き出す。")

    renumbered = _docx_bytes(build)
    ignored = docdiff.compare_documents("old.docx", old, "new.docx", renumbered)
    assert ignored["counts"]["change"] == 0
    strict = docdiff.compare_documents(
        "old.docx", old, "new.docx", renumbered, ignore_numbering=False
    )
    assert strict["counts"]["change"] == 2


def test_manual_table_cell_change() -> None:
    old = _manual()
    new = _manual("120万円")
    result = docdiff.compare_documents("old.docx", old, "new.docx", new)
    changes = [diff for diff in result["diffs"] if diff["kind"] == "change"]
    assert len(changes) == 1
    assert changes[0]["cells"]
    assert any(cell["new"] == "120万円" for cell in changes[0]["cells"])


def test_word_track_changes_default_to_accepted() -> None:
    def build(document: Document) -> None:
        paragraph = document.add_paragraph("この規程の目的")
        element = paragraph._p
        deleted = OxmlElement("w:del")
        deleted_run = OxmlElement("w:r")
        deleted_text = OxmlElement("w:delText")
        deleted_text.set(qn("xml:space"), "preserve")
        deleted_text.text = "とする"
        deleted_run.append(deleted_text)
        deleted.append(deleted_run)
        inserted = OxmlElement("w:ins")
        inserted_run = OxmlElement("w:r")
        inserted_text = OxmlElement("w:t")
        inserted_text.text = "です"
        inserted_run.append(inserted_text)
        inserted.append(inserted_run)
        element.append(deleted)
        element.append(inserted)

    raw = _docx_bytes(build)
    plain = _docx_bytes(lambda document: document.add_paragraph("この規程の目的です"))
    accepted = docdiff.compare_documents("rev.docx", raw, "plain.docx", plain)
    assert accepted["counts"]["change"] == 0
    original = _docx_bytes(lambda document: document.add_paragraph("この規程の目的とする"))
    before = docdiff.compare_documents(
        "rev.docx", raw, "plain.docx", original, word_revisions="original"
    )
    assert before["counts"]["change"] == 0


def test_word_numbering_is_materialized() -> None:
    def build(document: Document) -> None:
        numbering = document.part.numbering_part._element
        numbering.append(
            parse_xml(
                """
                <w:abstractNum xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" w:abstractNumId="0">
                  <w:lvl w:ilvl="0">
                    <w:start w:val="1"/>
                    <w:numFmt w:val="decimal"/>
                    <w:lvlText w:val="%1."/>
                  </w:lvl>
                </w:abstractNum>
                """
            )
        )
        numbering.append(
            parse_xml(
                """
                <w:num xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" w:numId="1">
                  <w:abstractNumId w:val="0"/>
                </w:num>
                """
            )
        )
        paragraph = document.add_paragraph("目的を定めます。")
        props = paragraph._p.get_or_add_pPr()
        num_pr = OxmlElement("w:numPr")
        ilvl = OxmlElement("w:ilvl")
        ilvl.set(qn("w:val"), "0")
        num_id = OxmlElement("w:numId")
        num_id.set(qn("w:val"), "1")
        num_pr.append(ilvl)
        num_pr.append(num_id)
        props.append(num_pr)

    numbered = _docx_bytes(build)
    plain = _docx_bytes(lambda document: document.add_paragraph("目的を定めます。"))
    result = docdiff.compare_documents("num.docx", numbered, "plain.docx", plain)
    assert result["counts"]["change"] == 0
    assert any(block["text"].startswith("1.") for block in result["oldBlocks"])


def test_pdf_and_word_share_one_wording_change() -> None:
    old = _regulation()
    pages = [
        [
            ("第1章 総則", 16),
            ("この規程は、文書の作成手続を定める。", 11),
            ("第2章 手続", 14),
            ("原案は企画課が作成する。", 11),
            ("付録の説明です。", 11),
        ]
    ]
    result = docdiff.compare_documents("old.docx", old, "new.pdf", _pdf(pages))
    assert result["oldFormat"] == "docx"
    assert result["newFormat"] == "pdf"
    assert result["counts"]["change"] == 1
    assert result["newPageCount"] == 1


def test_pdf_spaced_cjk_matches_word() -> None:
    word = _docx_bytes(lambda document: document.add_paragraph("契約書の目的は次のとおりとする。"))
    pdf = _pdf([[("契 約 書 の 目 的 は 次 の と お り と す る。", 11)]])
    result = docdiff.compare_documents("a.docx", word, "b.pdf", pdf)
    assert result["counts"]["change"] == 0


def test_wide_leading_still_joins_a_wrapped_paragraph() -> None:
    word = _docx_bytes(
        lambda document: (
            document.add_paragraph("これは折り返す文章の前半これは折り返す文章の後半です。"),
            document.add_paragraph("次の段落です。"),
        )
    )
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    height = A4[1]
    pdf.setFont(FONT, 11)
    pdf.drawString(72, height - 80, "これは折り返す文章の前半")
    pdf.drawString(72, height - 108, "これは折り返す文章の後半です。")
    pdf.drawString(72, height - 156, "次の段落です。")
    pdf.showPage()
    pdf.save()
    result = docdiff.compare_documents("a.docx", word, "b.pdf", buffer.getvalue())
    assert result["counts"] == {"change": 0, "insert": 0, "delete": 0, "move": 0}
    assert len(result["newBlocks"]) == 2


def test_wrapped_pdf_line_joins_into_one_paragraph() -> None:
    word = _docx_bytes(
        lambda document: document.add_paragraph("これは折り返す文章の前半これは折り返す文章の後半です。")
    )
    pdf = _pdf([[("これは折り返す文章の前半", 11), ("これは折り返す文章の後半です。", 11)]])
    result = docdiff.compare_documents("a.docx", word, "b.pdf", pdf)
    assert result["counts"]["change"] == 0
    assert len(result["newBlocks"]) == 1


def test_repeated_header_and_page_number_are_dropped() -> None:
    word = _docx_bytes(
        lambda document: (
            document.add_paragraph("本文の前半です。"),
            document.add_paragraph("本文の後半です。"),
        )
    )
    raw = _pdf_with_chrome()
    result = docdiff.compare_documents("a.docx", word, "b.pdf", raw)
    assert result["counts"]["change"] == 1
    assert all("内部資料" not in block["text"] for block in result["newBlocks"])


def _pdf_with_chrome() -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    height = A4[1]
    bodies = [
        ["本文の前半です。"],
        ["本文の後半を改めます。"],
    ]
    for index, lines in enumerate(bodies, start=1):
        pdf.setFont(FONT, 10)
        pdf.drawString(72, height - 28, "内部資料")
        pdf.setFont(FONT, 11)
        y = height - 90
        for line in lines:
            pdf.drawString(72, y, line)
            y -= 20
        pdf.setFont(FONT, 10)
        pdf.drawString(280, 24, str(index))
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def test_pdf_wrapped_table_cell_stays_in_the_row() -> None:
    def build(document: Document) -> None:
        _add_heading(document, "構成")
        table = document.add_table(rows=3, cols=2)
        values = [
            ("項目", "内容"),
            ("区分", "これは長い説明の前半これは長い説明の後半です。"),
            ("端末", "Windows"),
        ]
        for row, pair in zip(table.rows, values):
            for cell_item, value in zip(row.cells, pair):
                cell_item.text = value
        document.add_paragraph("詳細は別紙による。")

    word = _docx_bytes(build)
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    height = A4[1]
    pdf.setFont(FONT, 16)
    pdf.drawString(72, height - 72, "構成")
    rows = [
        (height - 110, "項目", "内容"),
        (height - 132, "区分", "これは長い説明の前半"),
        (height - 150, "", "これは長い説明の後半です。"),
        (height - 172, "端末", "Windows"),
    ]
    pdf.setFont(FONT, 11)
    for y, left, right in rows:
        if left:
            pdf.drawString(72, y, left)
        pdf.drawString(150, y, right)
    pdf.drawString(72, height - 210, "詳細は別紙による。")
    pdf.save()
    result = docdiff.compare_documents("a.docx", word, "b.pdf", buffer.getvalue())
    assert result["counts"] == {"change": 0, "insert": 0, "delete": 0, "move": 0}
    tables = [block for block in result["newBlocks"] if block["kind"] == "table"]
    assert len(tables) == 1
    assert tables[0]["grid"][1][1] == "これは長い説明の前半これは長い説明の後半です。"
    assert tables[0]["grid"][2] == ["端末", "Windows"]


def _png(color: bytes = b"\xff\x00\x00") -> bytes:
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"\x00" + color)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


def test_embedded_pdf_picture_becomes_png() -> None:
    from docdiff.images import to_display

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(120, 80))
    pdf.setFont(FONT, 11)
    pdf.drawString(10, 40, "図")
    pdf.save()
    shown = to_display(b"EMF" + buffer.getvalue(), "image/x-emf")
    assert shown is not None
    assert shown[0].startswith(b"\x89PNG")
    assert shown[1] == "image/png"
    assert to_display(_png(), "image/png") == (_png(), "image/png")


def test_word_image_is_marked_in_reading_order() -> None:
    png = _png()

    def build(document: Document) -> None:
        document.add_paragraph("前の文です。")
        document.add_picture(io.BytesIO(png))
        paragraph = document.add_paragraph("構成は")
        paragraph.add_run().add_picture(io.BytesIO(png))
        paragraph.add_run("のとおりです。")
        table = document.add_table(rows=1, cols=1)
        table.cell(0, 0).paragraphs[0].add_run().add_picture(io.BytesIO(png))
        document.add_paragraph("後の文です。")

    result = docdiff.compare_documents("a.docx", _docx_bytes(build), "b.docx", _docx_bytes(build))
    texts = [block["text"] for block in result["oldBlocks"]]
    assert "［画像］" in texts
    picture = next(block for block in result["oldBlocks"] if block["text"] == "［画像］")
    assert picture["images"] == [0]
    shown = docdiff.read_images("a.docx", _docx_bytes(build))
    assert shown[0] is not None and shown[0][0].startswith(b"\x89PNG")
    assert "構成は［画像］のとおりです。" in texts
    tables = [block for block in result["oldBlocks"] if block["kind"] == "table"]
    assert tables[0]["grid"] == [["［画像］"]]
    assert result["counts"] == {"change": 0, "insert": 0, "delete": 0, "move": 0}


def test_image_bytes_do_not_change_the_comparison() -> None:
    def build(color: bytes):
        def make(document: Document) -> None:
            document.add_paragraph("前の文です。")
            document.add_picture(io.BytesIO(_png(color)))
            document.add_paragraph("後の文です。")

        return make

    old = _docx_bytes(build(b"\xff\x00\x00"))
    new = _docx_bytes(build(b"\x00\x00\xff"))
    result = docdiff.compare_documents("a.docx", old, "b.docx", new)
    assert result["counts"] == {"change": 0, "insert": 0, "delete": 0, "move": 0}

    def without_image(document: Document) -> None:
        document.add_paragraph("前の文です。")
        document.add_paragraph("後の文です。")

    dropped = docdiff.compare_documents("a.docx", old, "b.docx", _docx_bytes(without_image))
    assert dropped["counts"]["delete"] == 1
    image = next(block for block in dropped["oldBlocks"] if block["text"] == "［画像］")
    assert any(diff["kind"] == "delete" and diff["oldId"] == image["id"] for diff in dropped["diffs"])


def test_pdf_image_is_marked_in_reading_order() -> None:
    from reportlab.lib.utils import ImageReader

    png = _png()

    def build(document: Document) -> None:
        document.add_paragraph("前の文です。")
        document.add_picture(io.BytesIO(png))
        document.add_paragraph("後の文です。")

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    height = A4[1]
    pdf.setFont(FONT, 11)
    pdf.drawString(72, height - 80, "前の文です。")
    pdf.drawImage(ImageReader(io.BytesIO(png)), 72, height - 220, width=200, height=100)
    pdf.drawString(72, height - 260, "後の文です。")
    pdf.save()
    result = docdiff.compare_documents("a.docx", _docx_bytes(build), "b.pdf", buffer.getvalue())
    assert result["counts"] == {"change": 0, "insert": 0, "delete": 0, "move": 0}
    assert any(block["text"] == "［画像］" for block in result["newBlocks"])


def test_pdf_table_continues_on_the_next_page() -> None:
    def build(document: Document) -> None:
        table = document.add_table(rows=3, cols=2)
        for row, pair in zip(table.rows, [("項目", "内容"), ("期間", "1年"), ("金額", "100万円")]):
            for cell_item, value in zip(row.cells, pair):
                cell_item.text = value
        document.add_paragraph("詳細は別紙による。")

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    height = A4[1]
    pdf.setFont(FONT, 11)
    pdf.drawString(72, 120, "項目")
    pdf.drawString(150, 120, "内容")
    pdf.drawString(72, 98, "期間")
    pdf.drawString(150, 98, "1年")
    pdf.showPage()
    pdf.setFont(FONT, 11)
    pdf.drawString(72, height - 70, "金額")
    pdf.drawString(150, height - 70, "100万円")
    pdf.drawString(72, height - 110, "詳細は別紙による。")
    pdf.save()
    result = docdiff.compare_documents("a.docx", _docx_bytes(build), "b.pdf", buffer.getvalue())
    assert result["counts"] == {"change": 0, "insert": 0, "delete": 0, "move": 0}
    tables = [block for block in result["newBlocks"] if block["kind"] == "table"]
    assert len(tables) == 1
    assert len(tables[0]["grid"]) == 3


def test_pdf_table_cell_and_unreadable_pdf() -> None:
    word = _manual("100万円")
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    height = A4[1]
    pdf.setFont(FONT, 16)
    pdf.drawString(72, height - 80, "運用")
    rows = [("項目", "内容"), ("期間", "1年"), ("金額", "100万円")]
    y = height - 120
    for left, right in rows:
        pdf.setFont(FONT, 11)
        pdf.drawString(72, y, left)
        pdf.drawString(260, y, right)
        y -= 18
    pdf.drawString(72, y - 10, "詳細は別紙による。")
    pdf.save()
    result = docdiff.compare_documents("a.docx", word, "b.pdf", buffer.getvalue())
    assert result["counts"]["change"] == 0

    empty = io.BytesIO()
    blank = canvas.Canvas(empty, pagesize=A4)
    blank.showPage()
    blank.save()
    try:
        docdiff.compare_documents("a.pdf", empty.getvalue(), "b.pdf", empty.getvalue())
    except docdiff.DocDiffError as exc:
        assert exc.status == 422
    else:
        raise AssertionError("文字の無い PDF は止める")


def test_paragraph_of_several_sentences_splits_on_kuten() -> None:
    old = _docx_bytes(lambda document: document.add_paragraph("一文目です。二文目は旧です。三文目です。"))
    new = _docx_bytes(lambda document: document.add_paragraph("一文目です。二文目は新です。三文目です。"))
    result = docdiff.compare_documents("old.docx", old, "new.docx", new)
    assert result["counts"] == {"change": 1, "insert": 0, "delete": 0, "move": 0}
    changed = next(block for block in result["oldBlocks"] if block["id"] == result["diffs"][0]["oldId"])
    assert changed["text"] == "二文目は旧です。"
    assert [block["text"] for block in result["oldBlocks"]] == [
        "一文目です。",
        "二文目は旧です。",
        "三文目です。",
    ]


def test_ascii_period_and_touten_do_not_end_a_sentence() -> None:
    text = "Open GENAIのRFIです。SaaS. 2.1を、継続します。"
    raw = _docx_bytes(lambda document: document.add_paragraph(text))
    result = docdiff.compare_documents("a.docx", raw, "b.docx", raw)
    assert [block["text"] for block in result["oldBlocks"]] == [
        "Open GENAIのRFIです。",
        "SaaS. 2.1を、継続します。",
    ]


def test_marker_starts_a_piece_and_body_runs_to_the_next_kuten() -> None:
    def build(document: Document) -> None:
        _add_heading(document, "第1章 総則")
        document.add_paragraph("この規程は、文書の作成手続を定める。")
        document.add_paragraph("1. 回答の趣旨")
        document.add_paragraph("本文はこちらに書きます。")
        document.add_paragraph("2. 実施方法")

    raw = _docx_bytes(build)
    result = docdiff.compare_documents("a.docx", raw, "b.docx", raw)
    assert [block["text"] for block in result["oldBlocks"]] == [
        "第1章 総則この規程は、文書の作成手続を定める。",
        "1. 回答の趣旨本文はこちらに書きます。",
        "2. 実施方法",
    ]


def test_word_list_style_stays_separate_without_a_bullet_glyph() -> None:
    def build(document: Document) -> None:
        document.add_paragraph("項目の前半です", style="List Bullet")
        document.add_paragraph("項目の後半です", style="List Bullet")

    word = _docx_bytes(build)
    pdf = _pdf([[("•項目の前半です", 11), ("•項目の後半です", 11)]])
    result = docdiff.compare_documents("a.docx", word, "b.pdf", pdf)
    assert result["counts"] == {"change": 0, "insert": 0, "delete": 0, "move": 0}
    assert [block["text"] for block in result["oldBlocks"]] == ["項目の前半です", "項目の後半です"]


def test_wrapped_bullet_joins_across_pdf_lines() -> None:
    first = "•利用者は所属組織の標準的なウェブブラウザから、庁内ネットワークを経由して各課の担当者が"
    second = "引き続き利用できます。"
    sentence = first + second
    assert len(first) > 40
    assert len(second) > 8
    word = _docx_bytes(lambda document: document.add_paragraph(sentence))
    pdf = _pdf([[(first, 11), (second, 11)]])
    result = docdiff.compare_documents("a.docx", word, "b.pdf", pdf)
    assert result["counts"] == {"change": 0, "insert": 0, "delete": 0, "move": 0}
    assert [block["text"] for block in result["newBlocks"]] == [sentence]


def test_table_cell_sentence_matches_the_same_body_sentence() -> None:
    prose = _docx_bytes(
        lambda document: (
            document.add_paragraph("金額は100万円です。"),
            document.add_paragraph("詳細は別紙による。"),
        )
    )

    def build(document: Document) -> None:
        table = document.add_table(rows=1, cols=1)
        table.rows[0].cells[0].text = "金額は100万円です。"
        document.add_paragraph("詳細は別紙による。")

    table = _docx_bytes(build)
    result = docdiff.compare_documents("a.docx", prose, "b.docx", table)
    assert result["counts"]["change"] == 0
    assert result["counts"]["insert"] == 0
    assert result["counts"]["delete"] == 0
    assert any(block["kind"] == "table" for block in result["newBlocks"])


def test_flat_cid_boxes_stay_on_the_digit_line() -> None:
    """Linux の pdfium は CID の和文を高さ 0 で返す。数字と同じ行に残す。"""
    from docdiff.read_pdf import Glyph, _lines, _repair_boxes

    boxes = _repair_boxes(
        [
            (72.0, 761.9, 88.0, 761.9),
            (89.4, 761.9, 93.9, 773.2),
            (98.7, 761.9, 114.7, 761.9),
        ]
    )
    page_h = 841.89
    glyphs = [
        Glyph(ch, left, page_h - top, right, page_h - bottom)
        for ch, (left, bottom, right, top) in zip("第1章", boxes)
    ]
    lines = _lines(glyphs, 1, 595.0, page_h)
    assert [line.text for line in lines] == ["第1章"]


def test_pdf_page_image_is_png() -> None:
    image = docdiff.render_pdf_page(_pdf([[("本文です。", 11)]]), 0)
    assert image.startswith(b"\x89PNG")


def test_preview_places_text_when_only_part_is_contiguous() -> None:
    from docdiff.preview import locate_blocks

    pdf = _pdf([[("あいうえおかきくけこさしすせそたちつてと。", 12)]])
    blocks = [{"text": "あいうえおかきくけこさしすせそＸたちつてと。"}]
    assert locate_blocks(blocks, pdf, ignore_numbering=True) == 1
    assert blocks[0]["page"] == 1
    assert blocks[0]["bbox"][2] > blocks[0]["bbox"][0]


def test_preview_pdf_places_each_sentence_on_its_page() -> None:
    from docdiff.preview import locate_blocks

    pdf = _pdf([[("人口の規模です。", 12)], [("次のページです。", 12)]])
    blocks = [
        {"text": "人口の規模です。"},
        {"text": "次のページです。"},
        {"text": "［画像］"},
    ]
    count = locate_blocks(blocks, pdf, ignore_numbering=True)
    assert count == 2
    assert blocks[0]["page"] == 1
    assert blocks[1]["page"] == 2
    assert blocks[0]["bbox"][3] > blocks[0]["bbox"][1]
    assert "page" not in blocks[2]


def test_kangxi_radical_is_the_same_kanji() -> None:
    def doc(text: str) -> bytes:
        return _docx_bytes(lambda document: document.add_paragraph(text))

    same = docdiff.compare_documents(
        "a.docx",
        doc("人口の規模です。"),
        "b.docx",
        doc("\u2f08\u2f1dの規模です。"),
    )
    assert same["counts"] == {"change": 0, "insert": 0, "delete": 0, "move": 0}

    changed = docdiff.compare_documents(
        "a.docx",
        doc("人口は47万人です。"),
        "b.docx",
        doc("\u2f08\u2f1dは48万人です。"),
    )
    assert changed["counts"]["change"] == 1
    diff = changed["diffs"][0]
    old = next(block for block in changed["oldBlocks"] if block["id"] == diff["oldId"])
    new = next(block for block in changed["newBlocks"] if block["id"] == diff["newId"])
    marked_old = "".join(old["text"][start:end] for start, end in diff["oldSpans"])
    marked_new = "".join(new["text"][start:end] for start, end in diff["newSpans"])
    assert marked_old == "7"
    assert marked_new == "8"
    assert new["text"].startswith("人口")

    from docdiff.align import _spans
    from docdiff.normalize import fold_compat

    assert fold_compat("手続\ufffe費用") == "手続費用"
    assert _spans("手続-費用です。", "手続\ufffe費用です。") == ([[2, 3]], [])


def test_reject_legacy_doc_and_page_limit(monkeypatch) -> None:
    try:
        docdiff.compare_documents("a.doc", b"abc", "b.docx", _regulation())
    except docdiff.DocDiffError as exc:
        assert "docx" in exc.message
    else:
        raise AssertionError(".doc は拒否する")

    monkeypatch.setenv("DOC_DIFF_MAX_PAGES", "1")
    raw = _pdf([[("1ページです。", 11)], [("2ページです。", 11)]])
    try:
        docdiff.compare_documents("a.pdf", raw, "b.pdf", raw)
    except docdiff.DocDiffError as exc:
        assert exc.status == 400
    else:
        raise AssertionError("ページ上限を超えたら止める")
