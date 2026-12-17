"""読み順の文字列を文に分ける。

段落や行間では切らない。句点（。！？と全角の．）で切り、見出し・箇条書きの開始でも前の文を切る。
見出しのあとに本文が続くときは、次の句点まで一つにする。、と半角ピリオドは文の終わりにしない。
表は表のまま残し、セルの違いは表の中で示す。
"""

from __future__ import annotations

import re
import unicodedata

from .model import IMAGE_MARK, Block

_KANJI_NUM = "0-9〇零一二三四五六七八九十百千"
CHAPTER_START = re.compile(rf"^第[{_KANJI_NUM}]+[章節条]")
# 1. や 1) は文の開始。2.1 や SaaS. のピリオドでは切らない。
LIST_START = re.compile(
    r"^(?:"
    r"[0-9]+[.)）、](?![0-9])"
    r"|[0-9]+(?:[.\-][0-9]+)+(?=$|[　\s])"
    r"|[・●■•◦▪]"
    r")"
)
_END = re.compile(r"[。！？．]+")


def to_sentences(blocks: list[Block]) -> list[Block]:
    output: list[Block] = []
    parts: list[Block] = []

    def flush() -> None:
        nonlocal parts
        if parts:
            output.extend(_emit(parts))
        parts = []

    for block in blocks:
        if block.kind == "table":
            flush()
            output.extend(_table_pieces(block))
            continue
        if block.text.strip() == IMAGE_MARK:
            flush()
            output.append(block)
            continue
        if not block.text.strip():
            continue
        if parts and not _can_append(parts, block):
            flush()
        parts.append(block)
    flush()
    return output


def _can_append(parts: list[Block], nxt: Block) -> bool:
    text, _spans = _join_parts(parts)
    if _closed(text) or _is_marker(nxt):
        return False
    return True


def _is_marker(block: Block) -> bool:
    text = _norm(block.text)
    if block.kind in {"heading", "list_item"} or CHAPTER_START.match(text):
        return True
    return bool(LIST_START.match(text))


def _closed(text: str) -> bool:
    stripped = text.strip()
    return bool(stripped) and stripped[-1] in "。！？．"


def _emit(parts: list[Block]) -> list[Block]:
    text, spans = _join_parts(parts)
    pieces = _split_text(text)
    emitted: list[Block] = []
    for index, (start, end, sentence) in enumerate(pieces):
        page, bbox = _locate(spans, start, end)
        kind, level = _kind_level(spans, start, sentence, index == 0)
        warning = next(
            (block.warning for a, b, block in spans if a < end and b > start and block.warning),
            "",
        )
        emitted.append(
            Block(
                id="",
                kind=kind,
                text=sentence,
                level=level,
                page=page,
                bbox=bbox,
                warning=warning,
                images=_slice_images(text, spans, start, end),
            )
        )
    return emitted


def _table_pieces(block: Block) -> list[Block]:
    return [block]


def _join_parts(parts: list[Block]) -> tuple[str, list[tuple[int, int, Block]]]:
    text = ""
    spans: list[tuple[int, int, Block]] = []
    for block in parts:
        piece = block.text.strip()
        if not piece:
            continue
        if text and not (_cjk(text[-1]) or _cjk(piece[0])):
            addition = f" {piece}"
        else:
            addition = piece
        start = len(text)
        text += addition
        spans.append((start, len(text), block))
    return text, spans


def _split_text(text: str) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    if not text.strip():
        return found
    start = 0
    for match in _END.finditer(text):
        _append_piece(found, text, start, match.end())
        start = match.end()
    _append_piece(found, text, start, len(text))
    return found


def _append_piece(found: list[tuple[int, int, str]], text: str, start: int, end: int) -> None:
    raw = text[start:end]
    chunk = raw.strip()
    if not chunk:
        return
    lead = len(raw) - len(raw.lstrip())
    trail = len(raw) - len(raw.rstrip())
    found.append((start + lead, end - trail, chunk))


def _slice_images(
    text: str, spans: list[tuple[int, int, Block]], start: int, end: int
) -> list[int]:
    found: list[int] = []
    for _begin, _stop, block in spans:
        found.extend(block.images)
    before = text[:start].count(IMAGE_MARK)
    count = text[start:end].count(IMAGE_MARK)
    return found[before : before + count]


def _locate(
    spans: list[tuple[int, int, Block]], start: int, end: int
) -> tuple[int | None, tuple[float, float, float, float] | None]:
    covered = [block for a, b, block in spans if a < end and b > start]
    page = next((block.page for block in covered if block.page), None)
    boxes = [block.bbox for block in covered if block.bbox and block.page == page]
    if not boxes:
        return page, None
    return page, (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _kind_level(
    spans: list[tuple[int, int, Block]], start: int, sentence: str, first: bool
) -> tuple[str, int]:
    source = next((block for a, b, block in spans if a <= start < b), None)
    text = _norm(sentence)
    if CHAPTER_START.match(text) or (first and source is not None and source.kind == "heading"):
        level = source.level if source is not None and source.level else 1
        return "heading", level
    if LIST_START.match(text) or (first and source is not None and source.kind == "list_item"):
        return "list_item", 0
    return "paragraph", 0


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip()


def _cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3000 <= code <= 0x303F
        or 0x3040 <= code <= 0x30FF
        or 0x4E00 <= code <= 0x9FFF
        or 0xFF00 <= code <= 0xFFEF
    )
