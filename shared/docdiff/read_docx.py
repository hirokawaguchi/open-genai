"""docx を見出し・段落・箇条書き・表のブロックにする。

修正履歴は、既定では反映後（挿入を含め、削除を除く）を読む。
番号は numbering.xml の十進・和文番号・箇条書きだけ復元し、未知の形式は番号なしで続ける。
"""

from __future__ import annotations

import io
import re
from typing import Any

from docx.document import Document as DocumentClass
from docx.oxml.ns import qn
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from .images import to_display
from .model import IMAGE_MARK, Block, ReadResult

_BLIP = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
_IMAGEDATA = "{urn:schemas-microsoft-com:vml}imagedata"
_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"

_HEADING = re.compile(r"(?:Heading|見出し)\s*(\d+)", re.IGNORECASE)
_LIST_STYLE = re.compile(r"(?:list\s*(?:bullet|number)|箇条書き|番号付き)", re.IGNORECASE)
_KANJI_DIGITS = "〇一二三四五六七八九"


def read_docx(raw: bytes, *, revisions: str = "accepted", include_chrome: bool = False) -> ReadResult:
    import docx

    if revisions not in ("accepted", "original"):
        revisions = "accepted"
    document = docx.Document(io.BytesIO(raw))
    numbering = _load_numbering(document)
    counters: dict[tuple[str, int], int] = {}
    images = _ImageBin()
    blocks: list[Block] = []
    for block in _iter_blocks(document):
        if isinstance(block, Paragraph):
            item = _paragraph_block(block, revisions, numbering, counters, images)
            if item is not None:
                blocks.append(item)
        else:
            grid, image_ids = _table_grid(block, revisions, images)
            if not any(cell.strip() for row in grid for cell in row):
                continue
            text = "\n".join("\t".join(row) for row in grid)
            blocks.append(Block(id="", kind="table", text=text, grid=grid, images=image_ids))
    if include_chrome:
        chrome = _chrome_blocks(document, revisions, images)
        blocks = chrome + blocks
    for index, block in enumerate(blocks):
        block.id = f"b{index}"
    return ReadResult(fmt="docx", blocks=blocks, page_count=0, images=images.items)


def _iter_blocks(document: Any):
    body = document.element.body
    for child in body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, document)
        elif isinstance(child, CT_Tbl):
            yield Table(child, document)


class _ImageBin:
    def __init__(self) -> None:
        self.items: list[tuple[bytes, str] | None] = []
        self.seen: dict[tuple[int, str], int] = {}

    def add(self, part: Any, rel_id: str) -> int:
        key = (id(part), rel_id)
        if rel_id and key in self.seen:
            return self.seen[key]
        shown = _load_image(part, rel_id)
        index = len(self.items)
        self.items.append(shown)
        if rel_id:
            self.seen[key] = index
        return index


def _load_image(part: Any, rel_id: str) -> tuple[bytes, str] | None:
    if not rel_id or part is None:
        return None
    try:
        related = part.related_parts[rel_id]
    except KeyError:
        return None
    blob = getattr(related, "blob", None)
    if not blob:
        return None
    return to_display(blob, getattr(related, "content_type", "") or "")


def _paragraph_block(
    paragraph: Paragraph,
    revisions: str,
    numbering: dict,
    counters: dict,
    images: _ImageBin,
) -> Block | None:
    text, image_ids = _visible_text(paragraph._p, revisions, getattr(paragraph, "part", None), images)
    text = text.strip()
    if not text:
        return None
    level = _heading_level(paragraph)
    prefix = _number_prefix(paragraph, numbering, counters)
    if prefix and not text.startswith(prefix.strip()):
        text = f"{prefix}{text}"
    listed = bool(prefix) or _list_style(paragraph)
    kind = "heading" if level else "list_item" if listed else "paragraph"
    return Block(id="", kind=kind, text=text, level=level or 0, images=image_ids)


def _list_style(paragraph: Paragraph) -> bool:
    style = paragraph.style
    if style is None:
        return False
    for token in (getattr(style, "name", None) or "", getattr(style, "style_id", None) or ""):
        if _LIST_STYLE.search(str(token)):
            return True
    return False


def _heading_level(paragraph: Paragraph) -> int | None:
    style = paragraph.style
    if style is None:
        return None
    for token in (getattr(style, "name", None) or "", getattr(style, "style_id", None) or ""):
        matched = _HEADING.search(str(token))
        if matched:
            return int(matched.group(1))
        if str(token).strip().lower() in {"title", "タイトル"}:
            return 1
    return None


def _visible_text(element: Any, revisions: str, part: Any, images: _ImageBin) -> tuple[str, list[int]]:
    parts: list[str] = []
    image_ids: list[int] = []
    for node in element.iter():
        if _inside(node, _FALLBACK):
            continue
        if node.tag == qn("w:tab"):
            parts.append(" ")
            continue
        if node.tag in {_BLIP, _IMAGEDATA}:
            if revisions == "accepted" and _inside(node, qn("w:del")):
                continue
            if revisions == "original" and _inside(node, qn("w:ins")):
                continue
            rel_id = node.get(qn("r:embed")) or node.get(qn("r:id")) or ""
            parts.append(IMAGE_MARK)
            image_ids.append(images.add(part, rel_id))
            continue
        if node.tag == qn("w:t"):
            if revisions == "accepted" and _inside(node, qn("w:del")):
                continue
            if revisions == "original" and _inside(node, qn("w:ins")):
                continue
            parts.append(node.text or "")
        elif node.tag == qn("w:delText") and revisions == "original":
            parts.append(node.text or "")
    return "".join(parts), image_ids


def _inside(node: Any, tag: str) -> bool:
    parent = node.getparent()
    while parent is not None:
        if parent.tag == tag:
            return True
        parent = parent.getparent()
    return False


def _table_grid(table: Table, revisions: str, images: _ImageBin) -> tuple[list[list[str]], list[int]]:
    grid: list[list[str]] = []
    image_ids: list[int] = []
    part = getattr(table, "part", None)
    for row in table.rows:
        cells: list[str] = []
        row_ids: list[int] = []
        previous: str | None = None
        for cell in row.cells:
            chunks: list[str] = []
            found: list[int] = []
            for paragraph in cell.paragraphs:
                text, ids = _visible_text(paragraph._p, revisions, part, images)
                text = text.strip()
                if text:
                    chunks.append(text)
                    found.extend(ids)
            value = " ".join(chunks).strip()
            # 横結合は同じセルが繰り返される。
            if value == previous:
                continue
            cells.append(value)
            row_ids.extend(found)
            previous = value
        if any(cell.strip() for cell in cells):
            grid.append(cells)
            image_ids.extend(row_ids)
    return grid, image_ids


def _chrome_blocks(document: Any, revisions: str, images: _ImageBin) -> list[Block]:
    blocks: list[Block] = []
    seen: set[str] = set()
    for section in document.sections:
        for part in (section.header, section.footer):
            try:
                paragraphs = part.paragraphs
                owner = part.part
            except Exception:  # noqa: BLE001
                continue
            for paragraph in paragraphs:
                text, image_ids = _visible_text(paragraph._p, revisions, owner, images)
                text = text.strip()
                if text and text not in seen:
                    seen.add(text)
                    blocks.append(Block(id="", kind="paragraph", text=text, images=image_ids))
    return blocks


def _load_numbering(document: DocumentClass) -> dict[str, dict[int, dict[str, Any]]]:
    try:
        element = document.part.numbering_part._element
    except Exception:  # noqa: BLE001
        return {}
    abstracts: dict[str, dict[int, dict[str, Any]]] = {}
    for abstract in element.findall(qn("w:abstractNum")):
        abstract_id = abstract.get(qn("w:abstractNumId")) or ""
        levels: dict[int, dict[str, Any]] = {}
        for level in abstract.findall(qn("w:lvl")):
            ilvl = int(level.get(qn("w:ilvl")) or 0)
            fmt = level.find(qn("w:numFmt"))
            text = level.find(qn("w:lvlText"))
            start = level.find(qn("w:start"))
            levels[ilvl] = {
                "fmt": fmt.get(qn("w:val")) if fmt is not None else "decimal",
                "text": text.get(qn("w:val")) if text is not None else f"%{ilvl + 1}.",
                "start": int(start.get(qn("w:val"))) if start is not None else 1,
            }
        abstracts[abstract_id] = levels
    nums: dict[str, dict[int, dict[str, Any]]] = {}
    for num in element.findall(qn("w:num")):
        num_id = num.get(qn("w:numId")) or ""
        abstract = num.find(qn("w:abstractNumId"))
        if abstract is None:
            continue
        nums[num_id] = abstracts.get(abstract.get(qn("w:val")) or "", {})
    return nums


def _number_prefix(paragraph: Paragraph, numbering: dict, counters: dict[tuple[str, int], int]) -> str:
    props = paragraph._p.find(qn("w:pPr"))
    if props is None:
        return ""
    num_pr = props.find(qn("w:numPr"))
    if num_pr is None:
        return ""
    num_el = num_pr.find(qn("w:numId"))
    if num_el is None:
        return ""
    num_id = num_el.get(qn("w:val")) or ""
    if not num_id or num_id == "0" or num_id not in numbering:
        return ""
    ilvl_el = num_pr.find(qn("w:ilvl"))
    ilvl = int(ilvl_el.get(qn("w:val")) or 0) if ilvl_el is not None else 0
    level = numbering[num_id].get(ilvl)
    if not level:
        return ""
    for key in list(counters):
        if key[0] == num_id and key[1] > ilvl:
            del counters[key]
    key = (num_id, ilvl)
    if key not in counters:
        counters[key] = int(level["start"])
    else:
        counters[key] += 1
    value = counters[key]
    if level["fmt"] == "bullet":
        return "・ "
    rendered = _format_number(level["fmt"], value)
    values = {ilvl: rendered}
    label = re.sub(
        r"%(\d+)",
        lambda match: values.get(int(match.group(1)) - 1, ""),
        str(level["text"]),
    )
    if not label.strip():
        label = rendered
    return f"{label} "


def _format_number(fmt: str, value: int) -> str:
    if fmt in {"decimal", "decimalZero"}:
        return str(value)
    if fmt == "japaneseCounting":
        return _kanji(value)
    if fmt == "bullet":
        return "・"
    return str(value)


def _kanji(value: int) -> str:
    if value <= 0:
        return str(value)
    if value < 10:
        return _KANJI_DIGITS[value]
    if value == 10:
        return "十"
    if value < 20:
        return "十" + _KANJI_DIGITS[value - 10]
    if value < 100:
        tens, ones = divmod(value, 10)
        return _KANJI_DIGITS[tens] + "十" + (_KANJI_DIGITS[ones] if ones else "")
    return str(value)
