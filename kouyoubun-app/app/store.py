"""案件の保存。本文は監査用の列には出さない。"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from pathlib import Path

from . import engine, extract
from .errors import KouyoubunError

_LOCK = threading.Lock()
_READY = False

MAX_BYTES = int(os.environ.get("KOYOUBUN_MAX_BYTES", str(10 * 1024 * 1024)))
MAX_CHARS = int(os.environ.get("KOYOUBUN_MAX_CHARS", "200000"))


def _root() -> Path:
    path = Path(os.environ.get("KOYOUBUN_DATA_DIR", "/data"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _db_path() -> Path:
    return Path(os.environ.get("KOYOUBUN_DB_PATH", str(_root() / "kouyoubun.db")))


def _connect() -> sqlite3.Connection:
    global _READY
    conn = sqlite3.connect(_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if not _READY:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cases (
                id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                source_name TEXT NOT NULL DEFAULT '',
                source_kind TEXT NOT NULL DEFAULT '',
                source_text TEXT NOT NULL DEFAULT '',
                profile TEXT NOT NULL DEFAULT 'standard',
                kanji INTEGER NOT NULL DEFAULT 1,
                kind TEXT NOT NULL DEFAULT 'auto',
                inspect_json TEXT NOT NULL DEFAULT '',
                fix_json TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kouyoubun_owner ON cases(tenant_id, user_id)")
        conn.commit()
        _READY = True
    return conn


def _case_dir(case_id: str) -> Path:
    path = _root() / "cases" / case_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _loads(raw: str) -> dict | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _public(row: sqlite3.Row, *, detail: bool) -> dict:
    inspect = _loads(row["inspect_json"])
    fixed = _loads(row["fix_json"])
    summary = (inspect or {}).get("summary") or {}
    item = {
        "id": row["id"],
        "title": row["title"],
        "sourceName": row["source_name"],
        "sourceKind": row["source_kind"],
        "profile": row["profile"],
        "kanji": bool(row["kanji"]),
        "kind": row["kind"],
        "inspected": inspect is not None,
        "fixed": fixed is not None,
        "summary": summary,
        "changeCount": (fixed or {}).get("changeCount") or 0,
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }
    if detail:
        item["sourceText"] = row["source_text"]
        item["inspect"] = inspect
        item["fix"] = fixed
    return item


def _owned(conn: sqlite3.Connection, tenant_id: str, user_id: str, case_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM cases WHERE id = ? AND tenant_id = ? AND user_id = ?",
        (case_id, tenant_id, user_id),
    ).fetchone()


def list_cases(tenant_id: str, user_id: str) -> list[dict]:
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM cases WHERE tenant_id = ? AND user_id = ? ORDER BY updated_at DESC",
                (tenant_id, user_id),
            ).fetchall()
        finally:
            conn.close()
    return [_public(row, detail=False) for row in rows]


def create_case(tenant_id: str, user_id: str, title: str) -> dict:
    name = (title or "").strip() or "無題"
    case_id = uuid.uuid4().hex
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO cases (id, tenant_id, user_id, title) VALUES (?, ?, ?, ?)",
                (case_id, tenant_id, user_id, name),
            )
            conn.commit()
            row = _owned(conn, tenant_id, user_id, case_id)
        finally:
            conn.close()
    _case_dir(case_id)
    return _public(row, detail=True)


def get_case(tenant_id: str, user_id: str, case_id: str) -> dict | None:
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
        finally:
            conn.close()
    return _public(row, detail=True) if row else None


def rename(tenant_id: str, user_id: str, case_id: str, title: str) -> dict | None:
    name = (title or "").strip() or "無題"
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            conn.execute(
                "UPDATE cases SET title = ?, updated_at = datetime('now') WHERE id = ?",
                (name, case_id),
            )
            conn.commit()
            row = _owned(conn, tenant_id, user_id, case_id)
        finally:
            conn.close()
    return _public(row, detail=True)


def delete(tenant_id: str, user_id: str, case_id: str) -> bool:
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return False
            conn.execute("DELETE FROM cases WHERE id = ?", (case_id,))
            conn.commit()
        finally:
            conn.close()
    folder = _root() / "cases" / case_id
    if folder.exists():
        for child in folder.iterdir():
            child.unlink()
        folder.rmdir()
    return True


def save_source(
    tenant_id: str,
    user_id: str,
    case_id: str,
    *,
    text: str | None = None,
    filename: str = "",
    raw: bytes | None = None,
) -> dict | None:
    if raw is not None:
        body = extract.extract_upload(filename, raw, max_bytes=MAX_BYTES, max_chars=MAX_CHARS)
        source_name = filename or "document"
        source_kind = "file"
    else:
        body = extract.normalize_paste(text or "", max_chars=MAX_CHARS)
        source_name = (filename or "").strip() or "貼り付け"
        source_kind = "paste"
        raw = body.encode("utf-8")
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            conn.execute(
                """
                UPDATE cases SET source_name = ?, source_kind = ?, source_text = ?,
                    inspect_json = '', fix_json = '', updated_at = datetime('now')
                WHERE id = ?
                """,
                (source_name, source_kind, body, case_id),
            )
            conn.commit()
            row = _owned(conn, tenant_id, user_id, case_id)
        finally:
            conn.close()
    folder = _case_dir(case_id)
    (folder / "source.bin").write_bytes(raw)
    (folder / "source.txt").write_text(body, encoding="utf-8")
    return _public(row, detail=True)


def inspect_case(
    tenant_id: str,
    user_id: str,
    case_id: str,
    *,
    profile: str,
    kanji: bool,
    kind: str,
) -> dict | None:
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
        finally:
            conn.close()
    if row is None:
        return None
    if not (row["source_text"] or "").strip():
        raise KouyoubunError("先に原稿を入れてください。")
    result = engine.inspect_text(row["source_text"], profile=profile, kanji=kanji, kind=kind)
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                UPDATE cases SET profile = ?, kanji = ?, kind = ?, inspect_json = ?,
                    fix_json = '', updated_at = datetime('now')
                WHERE id = ?
                """,
                (profile, 1 if kanji else 0, kind, json.dumps(result, ensure_ascii=False), case_id),
            )
            conn.commit()
            row = _owned(conn, tenant_id, user_id, case_id)
        finally:
            conn.close()
    return _public(row, detail=True)


def fix_case(tenant_id: str, user_id: str, case_id: str) -> dict | None:
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
        finally:
            conn.close()
    if row is None:
        return None
    if not (row["source_text"] or "").strip():
        raise KouyoubunError("先に原稿を入れてください。")
    if not row["inspect_json"]:
        raise KouyoubunError("先に点検してください。")
    result = engine.fix_text(
        row["source_text"],
        profile=row["profile"],
        kanji=bool(row["kanji"]),
        kind=row["kind"],
    )
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE cases SET fix_json = ?, updated_at = datetime('now') WHERE id = ?",
                (json.dumps(result, ensure_ascii=False), case_id),
            )
            conn.commit()
            row = _owned(conn, tenant_id, user_id, case_id)
        finally:
            conn.close()
    (_case_dir(case_id) / "fixed.txt").write_text(result["fixed"], encoding="utf-8")
    return _public(row, detail=True)


def source_file(tenant_id: str, user_id: str, case_id: str) -> tuple[str, bytes] | None:
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
        finally:
            conn.close()
    if row is None:
        return None
    path = _root() / "cases" / case_id / "source.bin"
    if path.exists():
        return row["source_name"] or "source.txt", path.read_bytes()
    text = row["source_text"] or ""
    if not text:
        return None
    return row["source_name"] or "source.txt", text.encode("utf-8")


def fixed_file(tenant_id: str, user_id: str, case_id: str) -> tuple[str, bytes] | None:
    case = get_case(tenant_id, user_id, case_id)
    if case is None:
        return None
    fixed = ((case.get("fix") or {}).get("fixed") or "")
    if not fixed:
        return None
    title = (case.get("title") or "kouyoubun").strip() or "kouyoubun"
    return f"{title}-fixed.txt", fixed.encode("utf-8")
