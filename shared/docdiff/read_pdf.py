"""文字入り PDF を、読み順の行と表にする。

行の折り返しは文へ結合する側でつなぐ。ページ画像も同じ pypdfium2 で描く。
座標はページ左上を原点にした 0–1。
"""

from __future__ import annotations

import io
import os
import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import dataclass

from .errors import DocDiffError
from .model import IMAGE_MARK, Block, ReadResult
from .sentences import CHAPTER_START, LIST_START

_PAGE_NO = re.compile(r"^(?:[-–—])?\d+(?:/\d+)?(?:[-–—])?$|^[pP]\.?\d+$")


def max_pages() -> int:
    return int(os.environ.get("DOC_DIFF_MAX_PAGES", "80"))


@dataclass
class Glyph:
    ch: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def height(self) -> float:
        return max(0.1, self.y1 - self.y0)

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0


@dataclass
class Line:
    text: str
    cells: list[str]
    cell_boxes: list[tuple[str, float, float]]
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    page: int
    page_w: float
    page_h: float

    @property
    def tabular(self) -> bool:
        return len([cell for cell in self.cells if cell.strip()]) >= 2


def read_pdf(raw: bytes, *, include_chrome: bool = False) -> ReadResult:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(raw)
    except Exception as exc:  # noqa: BLE001
        raise DocDiffError("このPDFを開けませんでした。", 422) from exc
    try:
        page_count = len(pdf)
        if page_count > max_pages():
            raise DocDiffError(f"PDFは{max_pages()}ページまでです。", 400)
        page_lines: list[Line] = []
        warnings: list[str] = []
        for index in range(page_count):
            page = pdf[index]
            width, height = page.get_size()
            glyphs = _glyphs(page, width, height)
            images = _image_lines(page, index + 1, width, height)
            page.close()
            columns, multi = _split_columns(glyphs, width)
            if multi and "段組の可能性があるため、読み順が前後していることがあります。" not in warnings:
                warnings.append("段組の可能性があるため、読み順が前後していることがあります。")
            for column in columns:
                page_lines.extend(_lines(column, index + 1, width, height))
            page_lines = _place_images(page_lines, images)
        kept = _drop_chrome(page_lines, include_chrome)
        blocks = _blocks(kept)
    finally:
        pdf.close()
    _ensure_readable(blocks)
    for index, block in enumerate(blocks):
        block.id = f"b{index}"
    return ReadResult(fmt="pdf", blocks=blocks, warnings=warnings, page_count=page_count)


def render_pdf_page(raw: bytes, page_index: int, scale: float = 1.6) -> bytes:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(raw)
    try:
        if page_index < 0 or page_index >= len(pdf):
            raise DocDiffError("ページが見つかりません。", 404)
        page = pdf[page_index]
        bitmap = page.render(scale=scale)
        try:
            image = bitmap.to_pil()
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            return buffer.getvalue()
        finally:
            bitmap.close()
            page.close()
    finally:
        pdf.close()


def _glyphs(page, width: float, height: float) -> list[Glyph]:
    textpage = page.get_textpage()
    try:
        raw: list[tuple[str, float, float, float, float]] = []
        for index in range(textpage.count_chars()):
            ch = textpage.get_text_range(index, 1) or ""
            if not ch or ch in "\n\r\x00":
                continue
            box = textpage.get_charbox(index)
            left, bottom, right, top = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
            if right < left or top < bottom:
                continue
            raw.append((ch, left, bottom, right, top))
        glyphs: list[Glyph] = []
        repaired = _repair_boxes([(left, bottom, right, top) for _, left, bottom, right, top in raw])
        for (ch, _, _, _, _), (left, bottom, right, top) in zip(raw, repaired):
            glyphs.append(
                Glyph(
                    ch=ch,
                    x0=left,
                    y0=height - top,
                    x1=right,
                    y1=height - bottom,
                )
            )
        return glyphs
    finally:
        textpage.close()


def _repair_boxes(
    boxes: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    """CID フォントは文字箱の高さが 0 でベースラインだけ返すことがある。

    そのままでは高さのない文字と、箱のある数字が別の行になる。
    高さがない文字は、字幅が字の大きさならその幅を、そうでなければ
    高さのある文字の中央値を、ベースラインから上へ広げる。
    句読点だけの高さで漢字の大きさを決めると、表の行間を取りこぼす。
    """
    heights = [top - bottom for _, bottom, _, top in boxes if top - bottom >= 0.5]
    typical = statistics.median(heights) if heights else 11.0
    repaired: list[tuple[float, float, float, float]] = []
    for left, bottom, right, top in boxes:
        if top - bottom < 0.5:
            width = right - left
            em = width if width >= 8.0 else typical
            top = bottom + max(em, 1.0)
        repaired.append((left, bottom, right, top))
    return repaired


def _split_columns(glyphs: list[Glyph], page_w: float) -> tuple[list[list[Glyph]], bool]:
    if len(glyphs) < 30 or page_w <= 0:
        return [glyphs], False
    bins = 40
    counts = [0] * bins
    for glyph in glyphs:
        center = (glyph.x0 + glyph.x1) / 2.0
        slot = min(bins - 1, max(0, int(center / page_w * bins)))
        counts[slot] += 1
    total = sum(counts) or 1
    empty = [count < total * 0.01 for count in counts]
    gaps: list[tuple[int, int]] = []
    index = 0
    while index < bins:
        if not empty[index]:
            index += 1
            continue
        end = index
        while end < bins and empty[end]:
            end += 1
        if end - index >= 3 and index >= 6 and end <= bins - 6:
            gaps.append((index, end))
        index = end
    if not gaps:
        return [glyphs], False
    bounds = [0.0]
    for start, end in gaps:
        bounds.append(((start + end) / 2.0) / bins * page_w)
    bounds.append(page_w + 1.0)
    columns: list[list[Glyph]] = []
    for left, right in zip(bounds, bounds[1:]):
        column = [glyph for glyph in glyphs if left <= (glyph.x0 + glyph.x1) / 2.0 < right]
        if column:
            columns.append(column)
    return (columns or [glyphs]), len(columns) >= 3


def _lines(glyphs: list[Glyph], page: int, page_w: float, page_h: float) -> list[Line]:
    if not glyphs:
        return []
    ordered = sorted(glyphs, key=lambda glyph: (round(glyph.cy, 1), glyph.x0))
    heights = sorted(glyph.height for glyph in ordered)
    median_h = heights[len(heights) // 2]
    grouped: list[list[Glyph]] = [[ordered[0]]]
    for glyph in ordered[1:]:
        current = grouped[-1]
        center = sum(item.cy for item in current) / len(current)
        if abs(glyph.cy - center) > max(median_h, glyph.height) * 0.6:
            grouped.append([glyph])
        else:
            current.append(glyph)
    lines: list[Line] = []
    for group in grouped:
        group.sort(key=lambda glyph: glyph.x0)
        boxes = _cell_boxes(group)
        text = "".join(glyph.ch for glyph in group).strip()
        if not text:
            continue
        size = statistics.median(glyph.height for glyph in group)
        lines.append(
            Line(
                text=text,
                cells=[cell for cell, _x0, _x1 in boxes],
                cell_boxes=boxes,
                x0=min(glyph.x0 for glyph in group),
                y0=min(glyph.y0 for glyph in group),
                x1=max(glyph.x1 for glyph in group),
                y1=max(glyph.y1 for glyph in group),
                size=size,
                page=page,
                page_w=page_w,
                page_h=page_h,
            )
        )
    return lines


def _cell_boxes(glyphs: list[Glyph]) -> list[tuple[str, float, float]]:
    widths = sorted(max(0.1, glyph.x1 - glyph.x0) for glyph in glyphs)
    median_w = widths[len(widths) // 2]
    gap = max(median_w * 2.0, 10.0)
    groups = [[glyphs[0]]]
    for previous, glyph in zip(glyphs, glyphs[1:]):
        if glyph.x0 - previous.x1 > gap:
            groups.append([glyph])
        else:
            groups[-1].append(glyph)
    boxes: list[tuple[str, float, float]] = []
    for group in groups:
        text = "".join(glyph.ch for glyph in group).strip()
        if not text:
            continue
        boxes.append((text, min(glyph.x0 for glyph in group), max(glyph.x1 for glyph in group)))
    return boxes


def _image_lines(page, number: int, page_w: float, page_h: float) -> list[Line]:
    """図の位置に印を置く。小さい装飾と、画像の中身は見ない。"""
    found: list[Line] = []
    for obj in page.get_objects():
        if type(obj).__name__ != "PdfImage":
            continue
        left, bottom, right, top = obj.get_pos()
        if right - left < 36 or top - bottom < 36:
            continue
        y0 = page_h - top
        y1 = page_h - bottom
        found.append(
            Line(
                text=IMAGE_MARK,
                cells=[IMAGE_MARK],
                cell_boxes=[(IMAGE_MARK, left, right)],
                x0=left,
                y0=min(y0, y1),
                x1=right,
                y1=max(y0, y1),
                size=12.0,
                page=number,
                page_w=page_w,
                page_h=page_h,
            )
        )
    found.sort(key=lambda line: line.y0)
    return found


def _place_images(lines: list[Line], images: list[Line]) -> list[Line]:
    for image in images:
        index = 0
        while index < len(lines):
            line = lines[index]
            if line.page > image.page or (line.page == image.page and line.y0 >= image.y0):
                break
            index += 1
        lines.insert(index, image)
    return lines


def _drop_chrome(lines: list[Line], include_chrome: bool) -> list[Line]:
    if include_chrome:
        return lines
    margin_text: list[str] = []
    for line in lines:
        if line.text.strip() == IMAGE_MARK:
            continue
        if _in_margin(line) and not _is_page_number(line.text):
            margin_text.append(re.sub(r"\s+", "", line.text))
    repeated = {text for text, count in Counter(margin_text).items() if text and count >= 2}
    kept: list[Line] = []
    for line in lines:
        if line.text.strip() == IMAGE_MARK:
            kept.append(line)
            continue
        if not _in_margin(line):
            kept.append(line)
            continue
        if _is_page_number(line.text):
            continue
        if re.sub(r"\s+", "", line.text) in repeated:
            continue
        kept.append(line)
    return kept


def _in_margin(line: Line) -> bool:
    if line.page_h <= 0:
        return False
    return line.y0 < line.page_h * 0.08 or line.y1 > line.page_h * 0.92


def _is_page_number(text: str) -> bool:
    return bool(_PAGE_NO.fullmatch(re.sub(r"\s+", "", text)))


def _blocks(lines: list[Line]) -> list[Block]:
    """行は1件ずつ返す。折り返しの結合は文の区切り側で行う。"""
    sizes = [line.size for line in lines if line.text.strip()]
    body = statistics.median(sizes) if sizes else 11.0
    blocks: list[Block] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.text.strip():
            index += 1
            continue
        if line.tabular:
            rows, consumed = _collect_table(lines, index, body)
            if len(rows) >= 2:
                blocks.append(_table_from_rows(rows, consumed))
                index += len(consumed)
                continue
            paragraph = _paragraph_block([line], body)
            paragraph.warning = "表として読めていません"
            blocks.append(paragraph)
            index += 1
            continue
        blocks.append(_paragraph_block([line], body))
        index += 1
    return [block for block in blocks if block.text.strip()]


def _is_heading(line: Line, body: float) -> bool:
    text = line.text.strip()
    if not text or len(text) > 40:
        return False
    if line.size >= body * 1.18:
        return True
    return bool(CHAPTER_START.match(unicodedata.normalize("NFKC", text)))


def _paragraph_block(lines: list[Line], body: float) -> Block:
    text = _join(lines)
    kind = "paragraph"
    level = 0
    if len(lines) == 1 and _is_heading(lines[0], body):
        kind = "heading"
        level = 1
        if lines[0].size >= body * 1.45:
            level = 1
    elif LIST_START.match(unicodedata.normalize("NFKC", text)):
        kind = "list_item"
    return Block(
        id="",
        kind=kind,
        text=text,
        level=level,
        page=lines[0].page,
        bbox=_union(lines),
    )


def _collect_table(lines: list[Line], start: int, body: float) -> tuple[list[list[str]], list[Line]]:
    """表の行を集める。折り返した行は、上のセルへ戻す。"""
    first = lines[start]
    group = [first]
    cursor = start + 1
    while cursor < len(lines):
        nxt = lines[cursor]
        if not nxt.cell_boxes or not _table_continues(group[-1], nxt, body):
            break
        group.append(nxt)
        cursor += 1
    bands = _column_bands(group)
    if len(bands) < 2:
        return [], []
    width = len(bands)
    rows = [_blank_row(width)]
    _fill_row(rows[-1], first, bands)
    consumed = [first]
    for nxt in group[1:]:
        placed = _place_line(nxt, bands, rows[-1])
        if placed is None:
            break
        kind, values = placed
        if kind == "append":
            for col, text, x1 in values:
                rows[-1][col] = (_join_cell(rows[-1][col][0], text), x1)
        else:
            row = _blank_row(width)
            for col, text, x1 in values:
                row[col] = (_join_cell(row[col][0], text), x1)
            if not any(cell[0] for cell in row):
                break
            rows.append(row)
        consumed.append(nxt)
    return [[cell[0] for cell in row] for row in rows], consumed


def _table_continues(previous: Line, nxt: Line, body: float) -> bool:
    if nxt.page == previous.page:
        return nxt.y0 - previous.y1 <= body * 2.4
    if nxt.page != previous.page + 1 or previous.page_h <= 0 or nxt.page_h <= 0:
        return False
    return previous.y1 > previous.page_h * 0.72 and nxt.y0 < nxt.page_h * 0.22


def _column_bands(lines: list[Line]) -> list[tuple[float, float]]:
    """列の位置は、セルが一番多い行から取る。見出し行は列が足りないことがある。"""
    source = max(lines, key=lambda line: len(line.cell_boxes))
    boxes = source.cell_boxes
    if len(boxes) < 2:
        return []
    page_w = source.page_w
    bands: list[tuple[float, float]] = []
    for index, (_text, x0, _x1) in enumerate(boxes):
        right = boxes[index + 1][1] if index + 1 < len(boxes) else page_w
        bands.append((x0, max(right, x0 + 1.0)))
    return bands


def _blank_row(width: int) -> list[tuple[str, float]]:
    return [("", 0.0)] * width


def _fill_row(
    row: list[tuple[str, float]], line: Line, bands: list[tuple[float, float]]
) -> None:
    for col, text, x1 in _assigned(line, bands):
        row[col] = (_join_cell(row[col][0], text), x1)


def _place_line(
    line: Line,
    bands: list[tuple[float, float]],
    previous: list[tuple[str, float]],
) -> tuple[str, list[tuple[int, str, float]]] | None:
    assigned = _assigned(line, bands)
    if not assigned:
        return None
    columns = {col for col, _text, _x1 in assigned}
    if 0 in columns and len(columns) >= 2:
        if _overflowed(previous, bands, min(columns)):
            return "append", assigned
        return "row", assigned
    if columns == {0}:
        if _overflowed(previous, bands, 0):
            return "append", assigned
        return None
    return "append", assigned


def _overflowed(row: list[tuple[str, float]], bands: list[tuple[float, float]], col: int) -> bool:
    """前のセルが列の右端まで届いているとき、次の行はその続き。"""
    text, x1 = row[col]
    if not text:
        return False
    return x1 >= bands[col][1] - 8.0


def _assigned(line: Line, bands: list[tuple[float, float]]) -> list[tuple[int, str, float]]:
    found: list[tuple[int, str, float]] = []
    for text, x0, x1 in line.cell_boxes:
        col = _column_for(x0, x1, bands)
        if col is None:
            return []
        found.append((col, text, x1))
    return found


def _column_for(x0: float, x1: float, bands: list[tuple[float, float]]) -> int | None:
    overlaps: list[tuple[float, int]] = []
    width = max(x1 - x0, 0.1)
    for index, (left, right) in enumerate(bands):
        overlap = min(x1, right) - max(x0, left)
        if overlap > 0:
            overlaps.append((overlap, index))
    if not overlaps:
        return None
    overlaps.sort(reverse=True)
    if len(overlaps) >= 2 and overlaps[1][0] > width * 0.35:
        return None
    return overlaps[0][1]


def _join_cell(base: str, more: str) -> str:
    more = more.strip()
    if not more:
        return base
    if not base:
        return more
    if _cjk(base[-1]) or _cjk(more[0]):
        return base + more
    return base + " " + more


def _table_from_rows(rows: list[list[str]], lines: list[Line]) -> Block:
    width = max(len(row) for row in rows)
    grid = [row + [""] * (width - len(row)) for row in rows]
    text = "\n".join("\t".join(row) for row in grid)
    first_page = [line for line in lines if line.page == lines[0].page]
    return Block(
        id="",
        kind="table",
        text=text,
        grid=grid,
        page=lines[0].page,
        bbox=_union(first_page or lines),
    )


def _join(lines: list[Line]) -> str:
    text = lines[0].text.strip()
    for line in lines[1:]:
        piece = line.text.strip()
        if not piece:
            continue
        if text and (_cjk(text[-1]) or _cjk(piece[0])):
            text += piece
        else:
            text += " " + piece
    return text


def _cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3000 <= code <= 0x303F
        or 0x3040 <= code <= 0x30FF
        or 0x4E00 <= code <= 0x9FFF
        or 0xFF00 <= code <= 0xFFEF
    )


def _union(lines: list[Line]) -> tuple[float, float, float, float] | None:
    page_w = lines[0].page_w
    page_h = lines[0].page_h
    if page_w <= 0 or page_h <= 0:
        return None
    return (
        max(0.0, min(line.x0 for line in lines) / page_w),
        max(0.0, min(line.y0 for line in lines) / page_h),
        min(1.0, max(line.x1 for line in lines) / page_w),
        min(1.0, max(line.y1 for line in lines) / page_h),
    )


def _ensure_readable(blocks: list[Block]) -> None:
    text = "".join(block.text for block in blocks)
    compact = re.sub(r"\s+", "", text)
    if not compact:
        raise DocDiffError(
            "このPDFから文字を読み取れませんでした。スキャン画像のPDFは対象外です。",
            422,
        )
    bad = sum(1 for ch in compact if ch == "\ufffd" or "\ue000" <= ch <= "\uf8ff")
    if bad / len(compact) > 0.3:
        raise DocDiffError("このPDFの文字が崩れているため、比較を止めました。", 422)
