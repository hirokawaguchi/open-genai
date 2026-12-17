"""変更一覧。列は位置、種別、判定、旧、新。"""

from __future__ import annotations

import io

from openpyxl import Workbook

_LABELS = {"change": "変更", "insert": "追加", "delete": "削除", "move": "移動"}


def build_xlsx(result: dict, *, include_moves: bool = False) -> bytes:
    blocks = {block["id"]: block for block in result.get("oldBlocks", [])}
    blocks.update({block["id"]: block for block in result.get("newBlocks", [])})
    book = Workbook()
    sheet = book.active
    sheet.title = "変更一覧"
    sheet.append(["位置", "種別", "判定", "旧", "新"])
    for diff in result.get("diffs", []):
        kind = diff.get("kind")
        if kind == "move" and not include_moves:
            continue
        if kind not in _LABELS:
            continue
        old = blocks.get(diff.get("oldId") or "")
        new = blocks.get(diff.get("newId") or "")
        judgment = diff.get("judgment") or {}
        sheet.append(
            [
                diff.get("location") or "",
                _LABELS[kind],
                judgment.get("label") or "",
                (old or {}).get("text") or "",
                (new or {}).get("text") or "",
            ]
        )
    for column, width in zip("ABCDE", (28, 10, 18, 48, 48)):
        sheet.column_dimensions[column].width = width
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
