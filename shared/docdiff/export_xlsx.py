"""改版履歴。先頭に文書と版、日付を書き、採用した差分だけを並べる。"""

from __future__ import annotations

import io
from datetime import date

from openpyxl import Workbook

_LABELS = {"change": "変更", "insert": "追加", "delete": "削除", "move": "移動"}
_SKIPPED = {"意味は同じ", "読み取りの疑い"}


def is_adopted(diff: dict) -> bool:
    """人が決めていればそれを使う。未決定は意味が変わる差分だけを採用にする。"""
    chosen = diff.get("adopted")
    if isinstance(chosen, bool):
        return chosen
    if diff.get("kind") == "move":
        return False
    label = str((diff.get("judgment") or {}).get("label") or "")
    if label in _SKIPPED:
        return False
    return diff.get("kind") in _LABELS


def build_xlsx(result: dict) -> bytes:
    blocks = {block["id"]: block for block in result.get("oldBlocks", [])}
    blocks.update({block["id"]: block for block in result.get("newBlocks", [])})
    release = result.get("release") if isinstance(result.get("release"), dict) else {}
    revised = str(release.get("revisedOn") or "").strip() or date.today().isoformat()
    book = Workbook()
    sheet = book.active
    sheet.title = "改版履歴"
    rows = [
        ("案件名", result.get("title") or ""),
        ("旧文書", result.get("oldName") or ""),
        ("新文書", result.get("newName") or ""),
        ("旧版", str(release.get("oldVersion") or "")),
        ("新版", str(release.get("newVersion") or "")),
        ("日付", revised),
        ("", ""),
        ("番号", "箇所", "種別", "変更前", "変更後"),
    ]
    for row in rows:
        sheet.append(list(row))
    number = 0
    for diff in result.get("diffs", []):
        kind = diff.get("kind")
        if kind not in _LABELS or not is_adopted(diff):
            continue
        number += 1
        old = blocks.get(diff.get("oldId") or "")
        new = blocks.get(diff.get("newId") or "")
        sheet.append(
            [
                number,
                diff.get("location") or "",
                _LABELS[kind],
                (old or {}).get("text") or "",
                (new or {}).get("text") or "",
            ]
        )
    for column, width in zip("ABCDE", (12, 28, 10, 48, 48)):
        sheet.column_dimensions[column].width = width
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
