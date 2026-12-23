"""案件の保存。監査向けの一覧には件数だけを出し、児童の中身は出さない。"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from . import engine
from .errors import HoikuError

_LOCK = threading.Lock()
_READY = False
MAX_TITLE = 80


def _root() -> Path:
    path = Path(os.environ.get("HOIKU_DATA_DIR", "/data"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _db_path() -> Path:
    return Path(os.environ.get("HOIKU_DB_PATH", str(_root() / "hoiku.db")))


def _max_bytes() -> int:
    return int(os.environ.get("HOIKU_MAX_BYTES", str(20 * 1024 * 1024)))


def _max_time() -> float:
    return float(os.environ.get("HOIKU_MAX_TIME_SECONDS", "30"))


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
                mapping_json TEXT NOT NULL,
                children_name TEXT NOT NULL DEFAULT '',
                children_format TEXT NOT NULL DEFAULT '',
                daycares_name TEXT NOT NULL DEFAULT '',
                daycares_format TEXT NOT NULL DEFAULT '',
                combination_name TEXT NOT NULL DEFAULT '',
                combination_format TEXT NOT NULL DEFAULT '',
                validation_json TEXT NOT NULL DEFAULT '',
                result_json TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_hoiku_owner ON cases(tenant_id, user_id)"
        )
        conn.commit()
        _READY = True
    return conn


def _case_dir(case_id: str) -> Path:
    path = _root() / "cases" / case_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _file_path(case_id: str, kind: str) -> Path:
    return _case_dir(case_id) / kind


def _title(value: str) -> str:
    title = (value or "").strip() or "無題の選考"
    if len(title) > MAX_TITLE:
        raise HoikuError(f"案件名は{MAX_TITLE}文字以内にしてください。")
    return title


def _mapping(raw: str) -> dict[str, dict[str, str]]:
    try:
        data = json.loads(raw) if raw else engine.default_mapping()
    except json.JSONDecodeError:
        data = engine.default_mapping()
    base = engine.default_mapping()
    if not isinstance(data, dict):
        return base
    for section, values in base.items():
        incoming = data.get(section)
        if not isinstance(incoming, dict):
            continue
        for key in values:
            value = incoming.get(key)
            if isinstance(value, str):
                values[key] = value.strip()
    return base


def _loads(raw: str) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _row_summary(row: sqlite3.Row) -> dict[str, Any]:
    result = _loads(row["result_json"]) or {}
    validation = _loads(row["validation_json"]) or {}
    summary = validation.get("summary") if isinstance(validation, dict) else {}
    return {
        "id": row["id"],
        "title": row["title"],
        "childrenName": row["children_name"],
        "daycaresName": row["daycares_name"],
        "combinationName": row["combination_name"],
        "validated": bool(validation),
        "valid": bool(isinstance(validation, dict) and validation.get("ok")),
        "matched": bool(result),
        "applied": int(result.get("applied") or (summary or {}).get("children_count") or 0),
        "assigned": int(result.get("assigned") or 0),
        "updatedAt": row["updated_at"],
    }


def _detail(row: sqlite3.Row) -> dict[str, Any]:
    body = _row_summary(row)
    body.update(
        {
            "mapping": _mapping(row["mapping_json"]),
            "validation": _loads(row["validation_json"]),
            "result": _public_result(_loads(row["result_json"])),
        }
    )
    return body


def _public_result(result: Any) -> dict[str, Any] | None:
    if not isinstance(result, dict):
        return None
    return {
        "assigned": result.get("assigned") or 0,
        "applied": result.get("applied") or 0,
        "unassigned": result.get("unassigned") or 0,
        "transferBack": result.get("transferBack") or 0,
        "byAge": result.get("byAge") or {},
        "rows": result.get("rows") or [],
        "meta": result.get("meta") or {},
    }


def _owned(conn: sqlite3.Connection, tenant_id: str, user_id: str, case_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM cases WHERE id=? AND tenant_id=? AND user_id=?",
        (case_id, tenant_id, user_id),
    ).fetchone()


def _touch(conn: sqlite3.Connection, case_id: str) -> None:
    conn.execute("UPDATE cases SET updated_at=datetime('now') WHERE id=?", (case_id,))


def list_cases(tenant_id: str, user_id: str) -> list[dict[str, Any]]:
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT * FROM cases
                WHERE tenant_id=? AND user_id=?
                ORDER BY updated_at DESC, created_at DESC
                """,
                (tenant_id, user_id),
            ).fetchall()
            return [_row_summary(row) for row in rows]
        finally:
            conn.close()


def create_case(tenant_id: str, user_id: str, title: str) -> dict[str, Any]:
    case_id = uuid.uuid4().hex
    mapping = json.dumps(engine.default_mapping(), ensure_ascii=False)
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO cases (id, tenant_id, user_id, title, mapping_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (case_id, tenant_id, user_id, _title(title), mapping),
            )
            conn.commit()
            row = _owned(conn, tenant_id, user_id, case_id)
            assert row is not None
            return _detail(row)
        finally:
            conn.close()


def get_case(tenant_id: str, user_id: str, case_id: str) -> dict[str, Any] | None:
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            return _detail(row) if row else None
        finally:
            conn.close()


def rename(tenant_id: str, user_id: str, case_id: str, title: str) -> dict[str, Any] | None:
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            conn.execute(
                "UPDATE cases SET title=?, updated_at=datetime('now') WHERE id=?",
                (_title(title), case_id),
            )
            conn.commit()
            updated = _owned(conn, tenant_id, user_id, case_id)
            return _detail(updated) if updated else None
        finally:
            conn.close()


def delete(tenant_id: str, user_id: str, case_id: str) -> bool:
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return False
            conn.execute("DELETE FROM cases WHERE id=?", (case_id,))
            conn.commit()
        finally:
            conn.close()
    folder = _root() / "cases" / case_id
    if folder.exists():
        for child in folder.iterdir():
            child.unlink()
        folder.rmdir()
    return True


def save_mapping(
    tenant_id: str, user_id: str, case_id: str, mapping: dict[str, Any]
) -> dict[str, Any] | None:
    cleaned = _mapping(json.dumps(mapping, ensure_ascii=False))
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            conn.execute(
                """
                UPDATE cases
                SET mapping_json=?, validation_json='', result_json='', updated_at=datetime('now')
                WHERE id=?
                """,
                (json.dumps(cleaned, ensure_ascii=False), case_id),
            )
            conn.commit()
            updated = _owned(conn, tenant_id, user_id, case_id)
            return _detail(updated) if updated else None
        finally:
            conn.close()


def save_file(
    tenant_id: str,
    user_id: str,
    case_id: str,
    kind: str,
    filename: str,
    raw: bytes,
) -> dict[str, Any] | None:
    if kind not in engine.FILE_KINDS:
        raise HoikuError("ファイルの種類が違います。")
    if not raw:
        raise HoikuError("ファイルが空です。")
    if len(raw) > _max_bytes():
        raise HoikuError("ファイルが大きすぎます。")
    file_format = engine.detect_format(filename)
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            _file_path(case_id, kind).write_bytes(raw)
            conn.execute(
                f"""
                UPDATE cases
                SET {kind}_name=?, {kind}_format=?, validation_json='', result_json='',
                    updated_at=datetime('now')
                WHERE id=?
                """,
                (filename, file_format, case_id),
            )
            conn.commit()
            updated = _owned(conn, tenant_id, user_id, case_id)
            return _detail(updated) if updated else None
        finally:
            conn.close()


def _clear_file(tenant_id: str, user_id: str, case_id: str, kind: str) -> dict[str, Any] | None:
    if kind not in engine.FILE_KINDS:
        raise HoikuError("ファイルの種類が違います。")
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            path = _file_path(case_id, kind)
            if path.is_file():
                path.unlink()
            conn.execute(
                f"""
                UPDATE cases
                SET {kind}_name='', {kind}_format='', validation_json='', result_json='',
                    updated_at=datetime('now')
                WHERE id=?
                """,
                (case_id,),
            )
            conn.commit()
            updated = _owned(conn, tenant_id, user_id, case_id)
            return _detail(updated) if updated else None
        finally:
            conn.close()


def load_sample(tenant_id: str, user_id: str, case_id: str) -> dict[str, Any] | None:
    children_name, children = engine.sample_bytes("children")
    daycares_name, daycares = engine.sample_bytes("daycares")
    saved = save_file(tenant_id, user_id, case_id, "children", children_name, children)
    if saved is None:
        return None
    saved = save_file(tenant_id, user_id, case_id, "daycares", daycares_name, daycares)
    if saved is None:
        return None
    try:
        combination_name, combination = engine.sample_bytes("combination")
    except HoikuError:
        return _clear_file(tenant_id, user_id, case_id, "combination")
    return save_file(tenant_id, user_id, case_id, "combination", combination_name, combination)


def source_file(
    tenant_id: str, user_id: str, case_id: str, kind: str
) -> tuple[str, bytes] | None:
    if kind not in engine.FILE_KINDS and kind != "result":
        raise HoikuError("ファイルの種類が違います。")
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            if kind == "result":
                result = _loads(row["result_json"])
                if not isinstance(result, dict):
                    return None
                data = engine.build_xlsx(
                    list(result.get("outputColumns") or []),
                    list(result.get("outputRows") or []),
                )
                return "matching_result.xlsx", data
            name = row[f"{kind}_name"]
            path = _file_path(case_id, kind)
            if not name or not path.is_file():
                return None
            return name, path.read_bytes()
        finally:
            conn.close()


def _loaded_files(row: sqlite3.Row) -> tuple[
    tuple[bytes, str] | None,
    tuple[bytes, str] | None,
    tuple[bytes, str] | None,
]:
    files: list[tuple[bytes, str] | None] = []
    for kind in engine.FILE_KINDS:
        name = row[f"{kind}_name"]
        fmt = row[f"{kind}_format"]
        path = _file_path(row["id"], kind)
        if name and fmt and path.is_file():
            files.append((path.read_bytes(), fmt))
        else:
            files.append(None)
    return files[0], files[1], files[2]


def validate_case(tenant_id: str, user_id: str, case_id: str) -> dict[str, Any] | None:
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            children, daycares, combination = _loaded_files(row)
            mapping = _mapping(row["mapping_json"])
        finally:
            conn.close()
    validation = engine.validate_files(children, daycares, combination, mapping)
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            conn.execute(
                """
                UPDATE cases
                SET validation_json=?, result_json='', updated_at=datetime('now')
                WHERE id=?
                """,
                (json.dumps(validation, ensure_ascii=False), case_id),
            )
            conn.commit()
            updated = _owned(conn, tenant_id, user_id, case_id)
            return _detail(updated) if updated else None
        finally:
            conn.close()


def match_case(tenant_id: str, user_id: str, case_id: str) -> dict[str, Any] | None:
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            children, daycares, combination = _loaded_files(row)
            mapping = _mapping(row["mapping_json"])
        finally:
            conn.close()
    validation = engine.validate_files(children, daycares, combination, mapping)
    if not validation.get("ok"):
        with _LOCK:
            conn = _connect()
            try:
                conn.execute(
                    """
                    UPDATE cases
                    SET validation_json=?, result_json='', updated_at=datetime('now')
                    WHERE id=?
                    """,
                    (json.dumps(validation, ensure_ascii=False), case_id),
                )
                conn.commit()
            finally:
                conn.close()
        raise HoikuError("データ確認を通してから選考してください。")
    result = engine.match_files(children, daycares, combination, mapping, _max_time())
    stored = dict(result)
    with _LOCK:
        conn = _connect()
        try:
            row = _owned(conn, tenant_id, user_id, case_id)
            if row is None:
                return None
            conn.execute(
                """
                UPDATE cases
                SET validation_json=?, result_json=?, updated_at=datetime('now')
                WHERE id=?
                """,
                (
                    json.dumps(validation, ensure_ascii=False),
                    json.dumps(stored, ensure_ascii=False),
                    case_id,
                ),
            )
            conn.commit()
            updated = _owned(conn, tenant_id, user_id, case_id)
            return _detail(updated) if updated else None
        finally:
            conn.close()
