"""棟と利用者ごとのカレンダー。連携 URL とフィードトークンは暗号化して保存する。"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet

from .crypto import CryptoError, decrypt, encrypt, load_fernet
from .ics import parse_ics, public_event

TOKYO = ZoneInfo("Asia/Tokyo")
MAX_SOURCES = 8
COLORS = ("#1a73e8", "#d50000", "#f4511e", "#f6bf26", "#33b679", "#0b8043", "#039be5", "#8e24aa")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Store:
    def __init__(self, path: str, fernet: Fernet):
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._fernet = fernet
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._init()

    def _init(self) -> None:
        with self._lock:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS sources (
                  id TEXT PRIMARY KEY,
                  tenant_id TEXT NOT NULL,
                  user_id TEXT NOT NULL,
                  label TEXT NOT NULL,
                  url_enc TEXT NOT NULL,
                  color TEXT NOT NULL,
                  kind TEXT NOT NULL,
                  ics_cache TEXT,
                  fetched_at TEXT,
                  error TEXT,
                  created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                  id TEXT PRIMARY KEY,
                  tenant_id TEXT NOT NULL,
                  user_id TEXT NOT NULL,
                  title TEXT NOT NULL,
                  notes TEXT,
                  location TEXT,
                  start_at TEXT NOT NULL,
                  end_at TEXT NOT NULL,
                  all_day INTEGER NOT NULL,
                  rrule TEXT,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS feeds (
                  tenant_id TEXT NOT NULL,
                  user_id TEXT NOT NULL,
                  token_hash TEXT NOT NULL UNIQUE,
                  token_enc TEXT NOT NULL,
                  identity_enc TEXT,
                  overlay_json TEXT,
                  updated_at TEXT NOT NULL,
                  PRIMARY KEY (tenant_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS hidden (
                  tenant_id TEXT NOT NULL,
                  user_id TEXT NOT NULL,
                  calendar_id TEXT NOT NULL,
                  PRIMARY KEY (tenant_id, user_id, calendar_id)
                );
                """
            )
            self._db.commit()

    def list_sources(self, tenant_id: str, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM sources WHERE tenant_id = ? AND user_id = ? ORDER BY created_at",
                (tenant_id, user_id),
            ).fetchall()
        return [self._public_source(row) for row in rows]

    def _public_source(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "label": row["label"],
            "color": row["color"],
            "kind": row["kind"],
            "fetchedAt": row["fetched_at"] or "",
            "error": row["error"] or "",
        }

    def add_source(
        self,
        tenant_id: str,
        user_id: str,
        *,
        label: str,
        url: str,
        kind: str,
        ics_text: str = "",
    ) -> dict[str, Any]:
        sources = self.list_sources(tenant_id, user_id)
        if len(sources) >= MAX_SOURCES:
            raise ValueError("連携できるカレンダーは8件までです")
        source_id = str(uuid.uuid4())
        color = COLORS[len(sources) % len(COLORS)]
        now = _now()
        with self._lock:
            self._db.execute(
                """
                INSERT INTO sources (
                  id, tenant_id, user_id, label, url_enc, color, kind, ics_cache, fetched_at, error, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    source_id,
                    tenant_id,
                    user_id,
                    label[:80] or "カレンダー",
                    encrypt(self._fernet, url),
                    color,
                    kind,
                    ics_text,
                    now if ics_text else "",
                    "",
                    now,
                ),
            )
            self._db.commit()
        return self.get_source(tenant_id, user_id, source_id) or {}

    def get_source(self, tenant_id: str, user_id: str, source_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM sources WHERE id = ? AND tenant_id = ? AND user_id = ?",
                (source_id, tenant_id, user_id),
            ).fetchone()
        return self._public_source(row) if row else None

    def source_secret(self, tenant_id: str, user_id: str, source_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM sources WHERE id = ? AND tenant_id = ? AND user_id = ?",
                (source_id, tenant_id, user_id),
            ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "url": decrypt(self._fernet, row["url_enc"]) if row["kind"] == "url" else "",
            "kind": row["kind"],
            "ics": row["ics_cache"] or "",
        }

    def save_fetch(
        self,
        tenant_id: str,
        user_id: str,
        source_id: str,
        *,
        ics_text: str = "",
        error: str = "",
    ) -> None:
        with self._lock:
            self._db.execute(
                """
                UPDATE sources SET ics_cache = ?, fetched_at = ?, error = ?
                WHERE id = ? AND tenant_id = ? AND user_id = ?
                """,
                (ics_text, _now() if not error else "", error[:300], source_id, tenant_id, user_id),
            )
            self._db.commit()

    def delete_source(self, tenant_id: str, user_id: str, source_id: str) -> bool:
        with self._lock:
            cur = self._db.execute(
                "DELETE FROM sources WHERE id = ? AND tenant_id = ? AND user_id = ?",
                (source_id, tenant_id, user_id),
            )
            self._db.commit()
            return cur.rowcount > 0

    def list_local(self, tenant_id: str, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM events WHERE tenant_id = ? AND user_id = ? ORDER BY start_at",
                (tenant_id, user_id),
            ).fetchall()
        return [self._local_event(row) for row in rows]

    def _local_event(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "uid": row["id"],
            "calendarId": "local",
            "source": "local",
            "title": row["title"],
            "notes": row["notes"] or "",
            "location": row["location"] or "",
            "start": row["start_at"],
            "end": row["end_at"],
            "allDay": bool(row["all_day"]),
            "editable": True,
            "href": "",
            "color": "#1a73e8",
            "rrule": row["rrule"] or "",
        }

    def create_event(self, tenant_id: str, user_id: str, body: dict[str, Any]) -> dict[str, Any]:
        event_id = str(uuid.uuid4())
        now = _now()
        title, notes, location, start, end, all_day, rrule = _event_fields(body)
        with self._lock:
            self._db.execute(
                """
                INSERT INTO events (
                  id, tenant_id, user_id, title, notes, location, start_at, end_at, all_day, rrule, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (event_id, tenant_id, user_id, title, notes, location, start, end, all_day, rrule, now, now),
            )
            self._db.commit()
        found = [item for item in self.list_local(tenant_id, user_id) if item["id"] == event_id]
        return found[0]

    def update_event(self, tenant_id: str, user_id: str, event_id: str, body: dict[str, Any]) -> dict[str, Any] | None:
        current = next((item for item in self.list_local(tenant_id, user_id) if item["id"] == event_id), None)
        if not current:
            return None
        merged = {**current, **body}
        title, notes, location, start, end, all_day, rrule = _event_fields(merged)
        with self._lock:
            self._db.execute(
                """
                UPDATE events SET title=?, notes=?, location=?, start_at=?, end_at=?, all_day=?, rrule=?, updated_at=?
                WHERE id=? AND tenant_id=? AND user_id=?
                """,
                (title, notes, location, start, end, all_day, rrule, _now(), event_id, tenant_id, user_id),
            )
            self._db.commit()
        return next((item for item in self.list_local(tenant_id, user_id) if item["id"] == event_id), None)

    def delete_event(self, tenant_id: str, user_id: str, event_id: str) -> bool:
        with self._lock:
            cur = self._db.execute(
                "DELETE FROM events WHERE id = ? AND tenant_id = ? AND user_id = ?",
                (event_id, tenant_id, user_id),
            )
            self._db.commit()
            return cur.rowcount > 0

    def url_sources(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, tenant_id, user_id, url_enc FROM sources WHERE kind = 'url'"
            ).fetchall()
        found = []
        for row in rows:
            found.append(
                {
                    "id": row["id"],
                    "tenantId": row["tenant_id"],
                    "userId": row["user_id"],
                    "url": decrypt(self._fernet, row["url_enc"]),
                }
            )
        return found

    def imported_events(
        self, tenant_id: str, user_id: str, window_start: datetime, window_end: datetime
    ) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM sources WHERE tenant_id = ? AND user_id = ?",
                (tenant_id, user_id),
            ).fetchall()
        events: list[dict[str, Any]] = []
        for row in rows:
            text = row["ics_cache"] or ""
            if not text:
                continue
            parsed = parse_ics(text, source_id=row["id"], window_start=window_start, window_end=window_end)
            for item in parsed:
                item["color"] = row["color"]
                item["calendarLabel"] = row["label"]
                events.append(public_event(item) | {"color": row["color"], "calendarLabel": row["label"]})
        return events

    def hidden_ids(self, tenant_id: str, user_id: str) -> list[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT calendar_id FROM hidden WHERE tenant_id = ? AND user_id = ?",
                (tenant_id, user_id),
            ).fetchall()
        return [row["calendar_id"] for row in rows]

    def set_hidden(self, tenant_id: str, user_id: str, calendar_id: str, hidden: bool) -> None:
        with self._lock:
            if hidden:
                self._db.execute(
                    "INSERT OR IGNORE INTO hidden (tenant_id, user_id, calendar_id) VALUES (?,?,?)",
                    (tenant_id, user_id, calendar_id),
                )
            else:
                self._db.execute(
                    "DELETE FROM hidden WHERE tenant_id = ? AND user_id = ? AND calendar_id = ?",
                    (tenant_id, user_id, calendar_id),
                )
            self._db.commit()

    def ensure_feed(self, tenant_id: str, user_id: str) -> str:
        with self._lock:
            row = self._db.execute(
                "SELECT token_enc FROM feeds WHERE tenant_id = ? AND user_id = ?",
                (tenant_id, user_id),
            ).fetchone()
        if row:
            return decrypt(self._fernet, row["token_enc"])
        return self.rotate_feed(tenant_id, user_id)

    def rotate_feed(self, tenant_id: str, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        now = _now()
        with self._lock:
            self._db.execute(
                """
                INSERT INTO feeds (tenant_id, user_id, token_hash, token_enc, identity_enc, overlay_json, updated_at)
                VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(tenant_id, user_id) DO UPDATE SET
                  token_hash=excluded.token_hash,
                  token_enc=excluded.token_enc,
                  updated_at=excluded.updated_at
                """,
                (tenant_id, user_id, _hash_token(token), encrypt(self._fernet, token), "", "[]", now),
            )
            self._db.commit()
        return token

    def save_feed_context(
        self, tenant_id: str, user_id: str, *, identity: dict[str, Any], overlay: list[dict[str, Any]]
    ) -> None:
        self.ensure_feed(tenant_id, user_id)
        with self._lock:
            self._db.execute(
                """
                UPDATE feeds SET identity_enc = ?, overlay_json = ?, updated_at = ?
                WHERE tenant_id = ? AND user_id = ?
                """,
                (
                    encrypt(self._fernet, json.dumps(identity, ensure_ascii=False)),
                    json.dumps(overlay, ensure_ascii=False),
                    _now(),
                    tenant_id,
                    user_id,
                ),
            )
            self._db.commit()

    def feed_owner(self, token: str) -> dict[str, Any] | None:
        digest = _hash_token(token)
        with self._lock:
            row = self._db.execute("SELECT * FROM feeds WHERE token_hash = ?", (digest,)).fetchone()
        if not row:
            return None
        identity = {}
        if row["identity_enc"]:
            identity = json.loads(decrypt(self._fernet, row["identity_enc"]))
        overlay = json.loads(row["overlay_json"] or "[]")
        local = self.list_local(row["tenant_id"], row["user_id"])
        return {
            "tenantId": row["tenant_id"],
            "userId": row["user_id"],
            "identity": identity,
            "overlay": overlay if isinstance(overlay, list) else [],
            "local": local,
        }

    def save_feed_overlay(self, token: str, overlay: list[dict[str, Any]]) -> bool:
        digest = _hash_token(token)
        with self._lock:
            cur = self._db.execute(
                "UPDATE feeds SET overlay_json = ?, updated_at = ? WHERE token_hash = ?",
                (json.dumps(overlay, ensure_ascii=False), _now(), digest),
            )
            self._db.commit()
            return cur.rowcount > 0

    def feed_ics(self, token: str) -> str | None:
        owner = self.feed_owner(token)
        if not owner:
            return None
        from .ics import emit_ics

        events = list(owner.get("local") or [])
        for item in owner.get("overlay") or []:
            if isinstance(item, dict):
                events.append(item)
        return emit_ics(events)

    def feed_events(self, tenant_id: str, user_id: str) -> list[dict[str, Any]]:
        overlay = []
        with self._lock:
            row = self._db.execute(
                "SELECT overlay_json FROM feeds WHERE tenant_id = ? AND user_id = ?",
                (tenant_id, user_id),
            ).fetchone()
        if row:
            overlay = json.loads(row["overlay_json"] or "[]")
        events = self.list_local(tenant_id, user_id)
        for item in overlay if isinstance(overlay, list) else []:
            if isinstance(item, dict):
                events.append(item)
        return events


def _event_fields(body: dict[str, Any]) -> tuple[str, str, str, str, str, int, str]:
    title = str(body.get("title") or "").strip()[:300]
    if not title:
        raise ValueError("題名は必須です")
    notes = str(body.get("notes") or "")[:4000]
    location = str(body.get("location") or "")[:300]
    start = _parse_iso(body.get("start"))
    end = _parse_iso(body.get("end") or body.get("start"))
    all_day = 1 if body.get("allDay") else 0
    if end <= start:
        end_dt = datetime.fromisoformat(start)
        end = (end_dt + (timedelta(days=1) if all_day else timedelta(hours=1))).isoformat()
    rrule = str(body.get("rrule") or "")[:200]
    if rrule and rrule not in {"DAILY", "WEEKLY", "MONTHLY"}:
        raise ValueError("繰り返しは毎日、毎週、毎月だけです")
    return title, notes, location, start, end, all_day, rrule


def _parse_iso(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("日時は必須です")
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("日時が不正です") from exc
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=TOKYO)
    return stamp.isoformat()


_STORE: Store | None = None


def get_store() -> Store:
    global _STORE
    if _STORE is None:
        path = os.environ.get("CALENDAR_DB_PATH", "/data/calendar.db")
        key_path = os.environ.get("CALENDAR_KEY_PATH", "/data/calendar.key")
        _STORE = Store(path, load_fernet(key_path))
    return _STORE
