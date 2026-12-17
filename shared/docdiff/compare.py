"""左右の形式を問わず、読み順の文で比べる。"""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

from .align import align
from .errors import DocDiffError
from .model import Block, ReadResult
from .normalize import match_key
from .read_docx import read_docx
from .read_pdf import read_pdf
from .sentences import to_sentences


def max_bytes() -> int:
    return int(os.environ.get("DOC_DIFF_MAX_BYTES", str(100 * 1024 * 1024)))


def compare_documents(
    old_name: str,
    old_bytes: bytes,
    new_name: str,
    new_bytes: bytes,
    *,
    ignore_numbering: bool = True,
    word_revisions: str = "accepted",
    include_chrome: bool = False,
) -> dict:
    if word_revisions not in ("accepted", "original"):
        raise DocDiffError("Word の読み方は反映後か反映前です。")
    old = _read(old_name, old_bytes, revisions=word_revisions, include_chrome=include_chrome, side="o")
    new = _read(new_name, new_bytes, revisions=word_revisions, include_chrome=include_chrome, side="n")
    _apply_keys(old.blocks, ignore_numbering=ignore_numbering)
    _apply_keys(new.blocks, ignore_numbering=ignore_numbering)
    old.blocks = [block for block in old.blocks if block.key]
    new.blocks = [block for block in new.blocks if block.key]
    raw_diffs = align(old.blocks, new.blocks, ignore_numbering=ignore_numbering)
    diffs = []
    counts = {"change": 0, "insert": 0, "delete": 0, "move": 0}
    for index, diff in enumerate(raw_diffs):
        payload = diff.to_dict()
        payload["id"] = f"d{index}"
        diffs.append(payload)
        if diff.kind in counts:
            counts[diff.kind] += 1
    warnings = list(dict.fromkeys([*old.warnings, *new.warnings]))
    return {
        "oldName": old_name,
        "newName": new_name,
        "oldFormat": old.fmt,
        "newFormat": new.fmt,
        "oldPageCount": old.page_count,
        "newPageCount": new.page_count,
        "warnings": warnings,
        "counts": counts,
        "diffs": diffs,
        "oldBlocks": [block.to_dict() for block in old.blocks],
        "newBlocks": [block.to_dict() for block in new.blocks],
    }


def read_images(
    name: str,
    raw: bytes,
    *,
    revisions: str = "accepted",
    include_chrome: bool = False,
) -> list[tuple[bytes, str] | None]:
    """比較結果の images 番号に対応する、表示用の画像。PDF は空。"""
    if _format(name, raw) != "docx":
        return []
    return read_docx(raw, revisions=revisions, include_chrome=include_chrome).images


def _read(name: str, raw: bytes, *, revisions: str, include_chrome: bool, side: str) -> ReadResult:
    if not raw:
        raise DocDiffError("空のファイルです。")
    if len(raw) > max_bytes():
        raise DocDiffError("ファイルが大きすぎます。")
    fmt = _format(name, raw)
    if fmt == "docx":
        result = read_docx(raw, revisions=revisions, include_chrome=include_chrome)
    else:
        result = read_pdf(raw, include_chrome=include_chrome)
    result.blocks = to_sentences(result.blocks)
    for index, block in enumerate(result.blocks):
        block.id = f"{side}{index}"
    return result


def _apply_keys(blocks: list[Block], *, ignore_numbering: bool) -> None:
    for block in blocks:
        source = block.text
        if block.grid:
            source = "\n".join("\t".join(row) for row in block.grid)
            block.text = source
        block.key = match_key(source, ignore_numbering=ignore_numbering)


def _format(name: str, raw: bytes) -> str:
    ext = Path(name or "").suffix.lower()
    if ext == ".doc":
        raise DocDiffError("古いWord形式（.doc）には対応していません。.docx で保存し直してください。")
    if ext == ".pdf" or raw.startswith(b"%PDF"):
        return "pdf"
    if ext == ".docx" or _is_docx(raw):
        return "docx"
    raise DocDiffError("Word（.docx）または文字入りPDFを選んでください。")


def _is_docx(raw: bytes) -> bool:
    if not raw.startswith(b"PK"):
        return False
    try:
        with zipfile.ZipFile(io_bytes(raw)) as archive:
            return "word/document.xml" in archive.namelist()
    except zipfile.BadZipFile:
        return False


def io_bytes(raw: bytes):
    import io

    return io.BytesIO(raw)
