"""比較結果の保存。本文は監査用の列には出さない。"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import sqlite3
import threading
import uuid
from pathlib import Path

import docdiff
from docdiff.errors import DocDiffError

from . import judge

_LOCK = threading.Lock()
_READY = False


def _root() -> Path:
    path = Path(os.environ.get("DOC_DIFF_DATA_DIR", "/data"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _db_path() -> Path:
    return Path(os.environ.get("DOC_DIFF_DB_PATH", str(_root() / "docdiff.db")))


def _connect() -> sqlite3.Connection:
    global _READY
    conn = sqlite3.connect(_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if not _READY:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS comparisons (
                id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                old_name TEXT NOT NULL,
                new_name TEXT NOT NULL,
                options_json TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_docdiff_owner ON comparisons(tenant_id, user_id)"
        )
        columns = {row[1] for row in conn.execute("PRAGMA table_info(comparisons)")}
        if "title" not in columns:
            conn.execute("ALTER TABLE comparisons ADD COLUMN title TEXT NOT NULL DEFAULT ''")
        conn.commit()
        _READY = True
    return conn


def _options(
    ignore_numbering: bool,
    word_revisions: str,
    include_chrome: bool,
) -> dict:
    if word_revisions not in ("accepted", "original"):
        raise DocDiffError("Word の読み方は反映後か反映前です。")
    return {
        "ignoreNumbering": bool(ignore_numbering),
        "wordRevisions": word_revisions,
        "includeChrome": bool(include_chrome),
    }


def _run(old_name: str, old_bytes: bytes, new_name: str, new_bytes: bytes, options: dict) -> dict:
    result = docdiff.compare_documents(
        old_name,
        old_bytes,
        new_name,
        new_bytes,
        ignore_numbering=options["ignoreNumbering"],
        word_revisions=options["wordRevisions"],
        include_chrome=options["includeChrome"],
    )
    result["options"] = options
    return result


def _clean_title(title: str) -> str:
    text = " ".join((title or "").split())
    if not text:
        raise DocDiffError("案件名を入力してください。")
    if len(text) > 200:
        raise DocDiffError("案件名は200文字までです。")
    return text


def _display_title(title: str, old_name: str, new_name: str) -> str:
    text = (title or "").strip()
    if text:
        return text
    if old_name or new_name:
        return f"{old_name} → {new_name}"
    return "無題"


def _empty_result(old_name: str, new_name: str, options: dict) -> dict:
    return {
        "oldName": old_name,
        "newName": new_name,
        "options": options,
        "warnings": [],
        "counts": {"change": 0, "insert": 0, "delete": 0, "move": 0},
        "diffs": [],
        "oldBlocks": [],
        "newBlocks": [],
        "oldFormat": "",
        "newFormat": "",
        "oldPageCount": 0,
        "newPageCount": 0,
    }


def _payload(row: sqlite3.Row) -> dict:
    parsed = json.loads(row["result_json"] or "{}")
    compared = bool(parsed.get("oldFormat"))
    if not compared:
        options = json.loads(row["options_json"] or "{}")
        if not options:
            options = _options(True, "accepted", False)
        parsed = _empty_result(row["old_name"], row["new_name"], options)
    parsed["id"] = row["id"]
    parsed["title"] = _display_title(row["title"], row["old_name"], row["new_name"])
    parsed["compared"] = compared
    return parsed


def create_case(*, tenant_id: str, user_id: str, title: str) -> dict:
    title = _clean_title(title)
    options = _options(True, "accepted", False)
    comparison_id = uuid.uuid4().hex
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO comparisons
                    (id, tenant_id, user_id, title, old_name, new_name, options_json, result_json)
                VALUES (?, ?, ?, ?, '', '', ?, ?)
                """,
                (
                    comparison_id,
                    tenant_id,
                    user_id,
                    title,
                    json.dumps(options, ensure_ascii=False),
                    "{}",
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM comparisons WHERE id = ?",
                (comparison_id,),
            ).fetchone()
        finally:
            conn.close()
    return _payload(row)


def rename(tenant_id: str, user_id: str, comparison_id: str, title: str) -> dict | None:
    title = _clean_title(title)
    with _LOCK:
        conn = _connect()
        try:
            cursor = conn.execute(
                """
                UPDATE comparisons SET title = ?
                WHERE id = ? AND tenant_id = ? AND user_id = ?
                """,
                (title, comparison_id, tenant_id, user_id),
            )
            conn.commit()
            if cursor.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM comparisons WHERE id = ?",
                (comparison_id,),
            ).fetchone()
        finally:
            conn.close()
    return _payload(row)


def list_summaries(tenant_id: str, user_id: str) -> list[dict]:
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT id, title, old_name, new_name, result_json, created_at
                FROM comparisons
                WHERE tenant_id = ? AND user_id = ?
                ORDER BY created_at DESC, id DESC
                """,
                (tenant_id, user_id),
            ).fetchall()
        finally:
            conn.close()
    items: list[dict] = []
    for row in rows:
        result = json.loads(row["result_json"] or "{}")
        compared = bool(result.get("oldFormat"))
        counts = result.get("counts") or {}
        items.append(
            {
                "id": row["id"],
                "title": _display_title(row["title"], row["old_name"], row["new_name"]),
                "oldName": row["old_name"],
                "newName": row["new_name"],
                "createdAt": row["created_at"],
                "compared": compared,
                "counts": {
                    "change": int(counts.get("change") or 0),
                    "insert": int(counts.get("insert") or 0),
                    "delete": int(counts.get("delete") or 0),
                    "move": int(counts.get("move") or 0),
                }
                if compared
                else None,
            }
        )
    return items


def get(tenant_id: str, user_id: str, comparison_id: str) -> dict | None:
    with _LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                """
                SELECT * FROM comparisons
                WHERE id = ? AND tenant_id = ? AND user_id = ?
                """,
                (comparison_id, tenant_id, user_id),
            ).fetchone()
        finally:
            conn.close()
    if row is None:
        return None
    return _payload(row)


def run(
    tenant_id: str,
    user_id: str,
    comparison_id: str,
    *,
    old_name: str,
    old_bytes: bytes,
    new_name: str,
    new_bytes: bytes,
    ignore_numbering: bool,
    word_revisions: str,
    include_chrome: bool,
) -> dict | None:
    current = get(tenant_id, user_id, comparison_id)
    if current is None:
        return None
    options = _options(ignore_numbering, word_revisions, include_chrome)
    result = _run(old_name, old_bytes, new_name, new_bytes, options)
    result["id"] = comparison_id
    result["title"] = current["title"]
    result["compared"] = True
    _carry_release(current, result)
    folder = _root() / comparison_id
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "old.bin").write_bytes(old_bytes)
    (folder / "new.bin").write_bytes(new_bytes)
    _save_images(folder, old_name, old_bytes, new_name, new_bytes, options)
    _store_word_previews(folder, result, old_name, old_bytes, new_name, new_bytes)
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                UPDATE comparisons
                SET old_name = ?, new_name = ?, options_json = ?, result_json = ?
                WHERE id = ? AND tenant_id = ? AND user_id = ?
                """,
                (
                    old_name,
                    new_name,
                    json.dumps(options, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False),
                    comparison_id,
                    tenant_id,
                    user_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return result


def rerun(
    tenant_id: str,
    user_id: str,
    comparison_id: str,
    *,
    ignore_numbering: bool,
    word_revisions: str,
    include_chrome: bool,
) -> dict | None:
    current = get(tenant_id, user_id, comparison_id)
    if current is None:
        return None
    if not current.get("compared"):
        raise DocDiffError("先に旧版と新版を選んで比較してください。")
    folder = _root() / comparison_id
    options = _options(ignore_numbering, word_revisions, include_chrome)
    result = _run(
        current["oldName"],
        (folder / "old.bin").read_bytes(),
        current["newName"],
        (folder / "new.bin").read_bytes(),
        options,
    )
    result["id"] = comparison_id
    result["title"] = current["title"]
    result["compared"] = True
    _carry_release(current, result)
    pages = folder / "pages"
    if pages.exists():
        for image in pages.glob("*.png"):
            image.unlink()
    old_bytes = (folder / "old.bin").read_bytes()
    new_bytes = (folder / "new.bin").read_bytes()
    _save_images(folder, current["oldName"], old_bytes, current["newName"], new_bytes, options)
    _store_word_previews(folder, result, current["oldName"], old_bytes, current["newName"], new_bytes)
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                UPDATE comparisons
                SET options_json = ?, result_json = ?
                WHERE id = ? AND tenant_id = ? AND user_id = ?
                """,
                (
                    json.dumps(options, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False),
                    comparison_id,
                    tenant_id,
                    user_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return result


def save_release(
    tenant_id: str,
    user_id: str,
    comparison_id: str,
    *,
    old_version: str,
    new_version: str,
    revised_on: str,
    decisions: list[dict],
) -> dict | None:
    current = get(tenant_id, user_id, comparison_id)
    if current is None:
        return None
    if not current.get("compared"):
        raise DocDiffError("先に旧版と新版を選んで比較してください。")
    revised = revised_on.strip()
    if revised and not _date_text(revised):
        raise DocDiffError("日付は YYYY-MM-DD で指定してください。")
    current["release"] = {
        "oldVersion": _short_text(old_version),
        "newVersion": _short_text(new_version),
        "revisedOn": revised,
    }
    chosen = {
        str(item.get("id") or ""): bool(item.get("adopted"))
        for item in decisions
        if str(item.get("id") or "")
    }
    for diff in current.get("diffs") or []:
        diff_id = str(diff.get("id") or "")
        if diff_id in chosen:
            diff["adopted"] = chosen[diff_id]
    _write_result(tenant_id, user_id, comparison_id, current)
    return get(tenant_id, user_id, comparison_id)


def _carry_release(current: dict, result: dict) -> None:
    release = current.get("release")
    if not isinstance(release, dict):
        return
    result["release"] = {
        "oldVersion": str(release.get("oldVersion") or ""),
        "newVersion": str(release.get("newVersion") or ""),
        "revisedOn": str(release.get("revisedOn") or ""),
    }


def _short_text(value: str) -> str:
    return " ".join(value.split())[:40]


def _date_text(value: str) -> bool:
    if len(value) != 10 or value[4] != "-" or value[7] != "-":
        return False
    year, month, day = value.split("-")
    if not (year.isdigit() and month.isdigit() and day.isdigit()):
        return False
    try:
        datetime.date(int(year), int(month), int(day))
    except ValueError:
        return False
    return True


def delete(tenant_id: str, user_id: str, comparison_id: str) -> bool:
    with _LOCK:
        conn = _connect()
        try:
            cursor = conn.execute(
                "DELETE FROM comparisons WHERE id = ? AND tenant_id = ? AND user_id = ?",
                (comparison_id, tenant_id, user_id),
            )
            conn.commit()
            deleted = cursor.rowcount > 0
        finally:
            conn.close()
    if not deleted:
        return False
    folder = _root() / comparison_id
    if folder.exists():
        shutil.rmtree(folder)
    return True


def original_file(tenant_id: str, user_id: str, comparison_id: str, side: str) -> tuple[str, bytes] | None:
    result = get(tenant_id, user_id, comparison_id)
    if result is None or side not in ("old", "new") or not result.get("compared"):
        return None
    name = result["oldName"] if side == "old" else result["newName"]
    path = _root() / comparison_id / ("old.bin" if side == "old" else "new.bin")
    if not name or not path.exists():
        return None
    return name, path.read_bytes()


def file_bytes(comparison_id: str, side: str) -> bytes:
    name = "old.bin" if side == "old" else "new.bin"
    return (_root() / comparison_id / name).read_bytes()


def _page_source(comparison_id: str, side: str, fmt: str) -> bytes | None:
    if fmt == "pdf":
        return file_bytes(comparison_id, side)
    if fmt == "docx":
        path = _root() / comparison_id / f"{side}-preview.pdf"
        if path.is_file():
            return path.read_bytes()
    return None


def _store_word_previews(
    folder: Path,
    result: dict,
    old_name: str,
    old_bytes: bytes,
    new_name: str,
    new_bytes: bytes,
) -> None:
    """Word は表示用の PDF を残し、文のページと枠を結果へ足す。失敗しても比較自体は残す。"""
    failed = False
    ignore = bool((result.get("options") or {}).get("ignoreNumbering", True))
    for side, _name, raw in (("old", old_name, old_bytes), ("new", new_name, new_bytes)):
        fmt = result["oldFormat"] if side == "old" else result["newFormat"]
        if fmt != "docx":
            continue
        dest = folder / f"{side}-preview.pdf"
        try:
            pdf = docdiff.docx_to_pdf(raw)
            blocks = result["oldBlocks"] if side == "old" else result["newBlocks"]
            count = docdiff.locate_blocks(blocks, pdf, ignore_numbering=ignore)
        except DocDiffError:
            failed = True
            if dest.exists():
                dest.unlink()
            continue
        dest.write_bytes(pdf)
        if side == "old":
            result["oldPageCount"] = count
        else:
            result["newPageCount"] = count
    if failed:
        warnings = result.setdefault("warnings", [])
        message = "Word のページ画像を作れませんでした。文の一覧で表示します。"
        if message not in warnings:
            warnings.append(message)


_IMAGE_EXT = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
}
_IMAGE_TYPE = {ext: media for media, ext in _IMAGE_EXT.items()}


def _save_images(
    folder: Path,
    old_name: str,
    old_bytes: bytes,
    new_name: str,
    new_bytes: bytes,
    options: dict,
) -> None:
    root = folder / "images"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    pairs = (("old", old_name, old_bytes), ("new", new_name, new_bytes))
    for side, name, raw in pairs:
        try:
            items = docdiff.read_images(
                name,
                raw,
                revisions=options["wordRevisions"],
                include_chrome=options["includeChrome"],
            )
        except DocDiffError:
            continue
        for index, item in enumerate(items):
            if not item:
                continue
            blob, content_type = item
            ext = _IMAGE_EXT.get(content_type, "png")
            (root / f"{side}-{index}.{ext}").write_bytes(blob)


def judge_diffs(tenant_id: str, user_id: str, comparison_id: str) -> dict | None:
    """未判定の差分を数件読む。移動は位置だけの違いとして記録する。"""
    current = get(tenant_id, user_id, comparison_id)
    if current is None:
        return None
    if not current.get("compared"):
        raise DocDiffError("先に旧版と新版を選んで比較してください。")
    diffs = current.get("diffs") or []
    changed = False
    for diff in diffs:
        if diff.get("kind") == "move" and not diff.get("judgment"):
            diff["judgment"] = {"label": "意味は同じ", "note": "位置だけ違います。"}
            changed = True
    if not judge.enabled():
        if changed:
            _write_result(tenant_id, user_id, comparison_id, current)
        current["judge"] = {"enabled": False, "remaining": 0}
        return current
    for batch in _judgment_batches(current)[:3]:
        pictures: list[tuple[str, bytes]] = []
        for diff in batch:
            for picture in _judgment_pictures(comparison_id, current, diff):
                if len(pictures) < 4:
                    pictures.append(picture)
        if len(batch) > 1:
            judgment = judge.classify_bundle(
                [_bundle_part(current, diff) for diff in batch],
                pictures,
            )
            judgment["group"] = str(batch[0].get("id") or "")
        else:
            diff = batch[0]
            old_block = _block(current, "oldBlocks", diff.get("oldId"))
            new_block = _block(current, "newBlocks", diff.get("newId"))
            judgment = judge.classify(
                kind=str(diff.get("kind") or ""),
                old_text=(old_block or {}).get("text") or "",
                new_text=(new_block or {}).get("text") or "",
                cells=list(diff.get("cells") or []),
                pictures=pictures,
            )
        for diff in batch:
            diff["judgment"] = dict(judgment)
        changed = True
        _write_result(tenant_id, user_id, comparison_id, current)
    remaining = sum(1 for diff in diffs if diff.get("kind") != "move" and not diff.get("judgment"))
    current["judge"] = {"enabled": True, "remaining": remaining}
    return current


def _judgment_batches(result: dict) -> list[list[dict]]:
    """未判定の差分。近い削除と追加は1つの束にして、先に読む。"""
    diffs = result.get("diffs") or []
    pieces = []
    for diff in diffs:
        if diff.get("kind") not in ("insert", "delete"):
            continue
        piece = _bundle_part(result, diff)
        piece["diff"] = diff
        pieces.append(piece)
    bundled: set[int] = set()
    batches: list[list[dict]] = []
    for bundle in judge.related_bundles(pieces):
        group = [piece["diff"] for piece in bundle]
        if any(not (diff.get("judgment") or {}).get("group") for diff in group):
            batches.append(group)
        bundled.update(id(diff) for diff in group)
    for diff in diffs:
        if diff.get("kind") == "move" or diff.get("judgment") or id(diff) in bundled:
            continue
        batches.append([diff])
    return batches


def _bundle_part(result: dict, diff: dict) -> dict:
    kind = str(diff.get("kind") or "")
    if kind == "delete":
        block_id = diff.get("oldId")
        blocks = result.get("oldBlocks") or []
    else:
        block_id = diff.get("newId")
        blocks = result.get("newBlocks") or []
    block = _block(result, "oldBlocks" if kind == "delete" else "newBlocks", block_id)
    return {
        "kind": kind,
        "index": _block_index(block_id),
        "side_count": len(blocks),
        "text": (block or {}).get("text") or "",
    }


def _block_index(block_id: str | None) -> int:
    raw = str(block_id or "")
    if len(raw) < 2 or not raw[1:].isdigit():
        return 0
    return int(raw[1:])


def _block(result: dict, key: str, block_id: str | None) -> dict | None:
    if not block_id:
        return None
    for block in result.get(key) or []:
        if block.get("id") == block_id:
            return block
    return None


def _judgment_pictures(comparison_id: str, result: dict, diff: dict) -> list[tuple[str, bytes]]:
    pictures: list[tuple[str, bytes]] = []
    for side, key, block_id in (
        ("old", "oldBlocks", diff.get("oldId")),
        ("new", "newBlocks", diff.get("newId")),
    ):
        block = _block(result, key, block_id)
        if not block:
            continue
        label = "旧の図" if side == "old" else "新の図"
        attached = False
        for index in (block.get("images") or [])[:2]:
            found = _image_file(comparison_id, side, int(index))
            if found:
                pictures.append((label, judge.limit_png(found[0])))
                attached = True
        if attached:
            continue
        bbox = block.get("bbox")
        page = block.get("page")
        fmt = result.get("oldFormat") if side == "old" else result.get("newFormat")
        source = _page_source(comparison_id, side, fmt or "")
        if source and bbox and page:
            try:
                png = docdiff.render_pdf_page(source, int(page) - 1)
            except DocDiffError:
                continue
            cropped = judge.crop_png(png, bbox)
            if cropped:
                pictures.append((f"{label}の該当箇所", cropped))
    return pictures[:4]


def _write_result(tenant_id: str, user_id: str, comparison_id: str, result: dict) -> None:
    stored = {
        key: value
        for key, value in result.items()
        if key not in {"id", "title", "compared", "judge"}
    }
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                UPDATE comparisons
                SET result_json = ?
                WHERE id = ? AND tenant_id = ? AND user_id = ?
                """,
                (json.dumps(stored, ensure_ascii=False), comparison_id, tenant_id, user_id),
            )
            conn.commit()
        finally:
            conn.close()


def embedded_image(
    tenant_id: str, user_id: str, comparison_id: str, side: str, index: int
) -> tuple[bytes, str] | None:
    if get(tenant_id, user_id, comparison_id) is None or side not in ("old", "new") or index < 0:
        return None
    return _image_file(comparison_id, side, index)


def _image_file(comparison_id: str, side: str, index: int) -> tuple[bytes, str] | None:
    if side not in ("old", "new") or index < 0:
        return None
    root = _root() / comparison_id / "images"
    if not root.is_dir():
        return None
    matches = sorted(path for path in root.glob(f"{side}-{index}.*") if path.is_file())
    if not matches:
        return None
    path = matches[0]
    return path.read_bytes(), _IMAGE_TYPE.get(path.suffix.lstrip("."), "application/octet-stream")


def page_png(tenant_id: str, user_id: str, comparison_id: str, side: str, page: int) -> bytes | None:
    result = get(tenant_id, user_id, comparison_id)
    if result is None or side not in ("old", "new"):
        return None
    fmt = result["oldFormat"] if side == "old" else result["newFormat"]
    count = result["oldPageCount"] if side == "old" else result["newPageCount"]
    source = _page_source(comparison_id, side, fmt)
    if source is None or page < 1 or page > count:
        return None
    cache = _root() / comparison_id / "pages" / f"{side}-{page}.png"
    if cache.exists():
        return cache.read_bytes()
    image = docdiff.render_pdf_page(source, page - 1)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(image)
    return image
