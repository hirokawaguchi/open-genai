"""Word を表示用のページ画像にする。比較に使う本文は変えない。"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path

from .errors import DocDiffError
from .model import IMAGE_MARK
from .normalize import match_key
from .read_pdf import _glyphs, _image_lines, _split_columns, max_pages


def docx_to_pdf(raw: bytes) -> bytes:
    """LibreOffice で .docx を PDF にする。ページの見た目用で、差分の入力にはしない。"""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise DocDiffError("Word のページ画像を作る LibreOffice がありません。", 503)
    with tempfile.TemporaryDirectory(prefix="docdiff-preview-") as tmp:
        root = Path(tmp)
        source = root / "source.docx"
        out = root / "out"
        profile = root / "profile"
        out.mkdir()
        profile.mkdir()
        source.write_bytes(raw)
        try:
            completed = subprocess.run(
                [
                    soffice,
                    "--headless",
                    "--norestore",
                    "--nolockcheck",
                    "--nologo",
                    f"-env:UserInstallation={profile.resolve().as_uri()}",
                    "--convert-to",
                    "pdf:writer_pdf_Export",
                    "--outdir",
                    str(out),
                    str(source),
                ],
                check=False,
                capture_output=True,
                timeout=int(os.environ.get("DOC_DIFF_PREVIEW_TIMEOUT", "90")),
                env={**os.environ, "HOME": tmp, "SAL_USE_VCLPLUGIN": "svp"},
            )
        except subprocess.TimeoutExpired as exc:
            raise DocDiffError("Word のページ画像の作成が時間内に終わりませんでした。", 422) from exc
        pdfs = sorted(out.glob("*.pdf"))
        if completed.returncode != 0 or not pdfs:
            raise DocDiffError("Word のページ画像を作れませんでした。", 422)
        data = pdfs[0].read_bytes()
        if not data.startswith(b"%PDF"):
            raise DocDiffError("Word のページ画像を作れませんでした。", 422)
        return data


def locate_blocks(blocks: list[dict], pdf: bytes, *, ignore_numbering: bool) -> int:
    """表示用 PDF の上で、各文のページと枠を埋める。ページ数を返す。"""
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(pdf)
    except Exception as exc:  # noqa: BLE001
        raise DocDiffError("Word のページ画像を開けませんでした。", 422) from exc
    try:
        page_count = min(len(document), max_pages())
        units: list[tuple[str, int, float, float, float, float]] = []
        images: list[tuple[int, list[float]]] = []
        for index in range(page_count):
            page = document[index]
            width, height = page.get_size()
            glyphs = _glyphs(page, width, height) if width > 0 and height > 0 else []
            if width > 0 and height > 0:
                for image in _image_lines(page, index + 1, width, height):
                    images.append((image.page, _norm_line(image)))
            page.close()
            columns, _multi = _split_columns(glyphs, width)
            ordered = []
            for column in columns:
                ordered.extend(_reading_order(column))
            for glyph in ordered:
                folded = unicodedata.normalize("NFKC", glyph.ch or "")
                for ch in folded:
                    if ch.isspace():
                        continue
                    units.append(
                        (
                            ch,
                            index + 1,
                            glyph.x0 / width,
                            glyph.y0 / height,
                            glyph.x1 / width,
                            glyph.y1 / height,
                        )
                    )
        stream = "".join(ch for ch, *_rest in units)
        cursor = 0
        image_at = 0
        for block in blocks:
            text = block.get("text") or ""
            if text.strip() == IMAGE_MARK:
                if image_at < len(images):
                    page, bbox = images[image_at]
                    image_at += 1
                    block["page"] = page
                    block["bbox"] = bbox
                continue
            key = match_key(text.replace(IMAGE_MARK, ""), ignore_numbering=ignore_numbering)
            if not key:
                continue
            matched, advance = _match_units(key, stream, units, cursor)
            if not matched:
                continue
            if advance > cursor:
                cursor = advance
            page = Counter(item[1] for item in matched).most_common(1)[0][0]
            on_page = [item for item in matched if item[1] == page]
            block["page"] = page
            block["bbox"] = [
                max(0.0, min(item[2] for item in on_page)),
                max(0.0, min(item[3] for item in on_page)),
                min(1.0, max(item[4] for item in on_page)),
                min(1.0, max(item[5] for item in on_page)),
            ]
        return page_count
    finally:
        document.close()


def _match_units(
    key: str, stream: str, units: list[tuple], cursor: int
) -> tuple[list[tuple], int]:
    """連続した全文、または同じページに集まる断片の文字位置を返す。"""
    found = stream.find(key, cursor)
    if found >= 0:
        return units[found : found + len(key)], found + len(key)
    width = 8
    if len(key) < width:
        return [], cursor
    hits: list[int] = []
    for start in range(0, len(key) - width + 1, width):
        piece = key[start : start + width]
        at = stream.find(piece, cursor)
        if at < 0:
            at = stream.find(piece)
        if at >= 0:
            hits.append(at)
    if not hits or (len(key) >= 24 and len(hits) * width < len(key) * 0.25):
        return [], cursor
    page = Counter(units[at][1] for at in hits).most_common(1)[0][0]
    voted = [at for at in hits if units[at][1] == page]
    if len(key) >= 24 and len(voted) * width < len(key) * 0.25:
        return [], cursor
    matched: list[tuple] = []
    for at in voted:
        matched.extend(units[at : at + width])
    return matched, max(voted) + width


def _reading_order(glyphs: list) -> list:
    """同じ行の文字は左から。行の上下は、文字箱のわずかなずれでは分けない。"""
    if not glyphs:
        return []
    ordered = sorted(glyphs, key=lambda glyph: (glyph.cy, glyph.x0))
    heights = sorted(glyph.height for glyph in ordered)
    median_h = heights[len(heights) // 2]
    lines: list[list] = [[ordered[0]]]
    for glyph in ordered[1:]:
        current = lines[-1]
        center = sum(item.cy for item in current) / len(current)
        if abs(glyph.cy - center) > max(median_h, glyph.height) * 0.6:
            lines.append([glyph])
        else:
            current.append(glyph)
    reading: list = []
    for line in lines:
        line.sort(key=lambda glyph: glyph.x0)
        reading.extend(line)
    return reading


def _norm_line(line) -> list[float]:
    return [
        max(0.0, line.x0 / line.page_w),
        max(0.0, line.y0 / line.page_h),
        min(1.0, line.x1 / line.page_w),
        min(1.0, line.y1 / line.page_h),
    ]
