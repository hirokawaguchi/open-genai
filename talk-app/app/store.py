"""トークの部屋、発言、スタンプ、添付、提案。チーム ID は持たない。"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .stamps import AGENT_ID, AGENT_NAME, MAX_BODY, check_attachment_sizes, stamp_label

PROPOSAL_KINDS = {"chosei_event", "ledger_row", "task_issue", "notebook_source"}
_TYPING_SECONDS = 4.0
_AGENT_SECONDS = 120.0
_typing: dict[str, dict[str, tuple[str, float]]] = {}
_agent_until: dict[str, float] = {}
_agent_count: dict[str, int] = {}
_agent_search: dict[str, int] = {}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _id() -> str:
    return str(uuid.uuid4())


def safe_filename(name: str) -> str:
    base = os.path.basename(str(name or "").replace("\x00", "")).strip()
    return (base[:180] or "file")


class TalkError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class Store:
    def __init__(self, db_path: str, files_dir: str) -> None:
        self.db_path = db_path
        self.files_dir = files_dir
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        Path(files_dir).mkdir(parents=True, exist_ok=True)
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS rooms (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    creator_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS members (
                    room_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (room_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    room_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    author_id TEXT NOT NULL,
                    author_name TEXT NOT NULL,
                    body TEXT NOT NULL DEFAULT '',
                    stamp_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_room ON messages(room_id, created_at);
                CREATE TABLE IF NOT EXISTS mentions (
                    message_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    PRIMARY KEY (message_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS reactions (
                    message_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    stamp_id TEXT NOT NULL,
                    PRIMARY KEY (message_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS attachments (
                    id TEXT PRIMARY KEY,
                    message_id TEXT NOT NULL,
                    room_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    media_type TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reads (
                    room_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    read_at TEXT NOT NULL,
                    PRIMARY KEY (room_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS bookmarks (
                    user_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    room_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, message_id)
                );
                CREATE TABLE IF NOT EXISTS proposals (
                    id TEXT PRIMARY KEY,
                    room_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    asked_by TEXT NOT NULL,
                    confirmed_by TEXT NOT NULL DEFAULT '',
                    target_id TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
            if "deleted_at" not in columns:
                conn.execute(
                    "ALTER TABLE messages ADD COLUMN deleted_at TEXT NOT NULL DEFAULT ''"
                )
            if "origin" not in columns:
                conn.execute(
                    "ALTER TABLE messages ADD COLUMN origin TEXT NOT NULL DEFAULT 'local'"
                )
            room_columns = {row[1] for row in conn.execute("PRAGMA table_info(rooms)")}
            if "bridge_gateway" not in room_columns:
                conn.execute(
                    "ALTER TABLE rooms ADD COLUMN bridge_gateway TEXT NOT NULL DEFAULT ''"
                )

    def create_room(
        self,
        *,
        tenant_id: str,
        user_id: str,
        display_name: str,
        name: str,
        members: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        title = (name or "").strip()
        if not title:
            raise TalkError(400, "部屋の名前を入力してください")
        if len(title) > 80:
            raise TalkError(400, "部屋の名前は80文字までです")
        room_id = _id()
        now = _now()
        people = [{"userId": user_id, "displayName": _name(display_name, user_id)}]
        seen = {user_id}
        for item in members or []:
            uid = str(item.get("userId") or "").strip()
            if not uid or uid == AGENT_ID or uid in seen:
                continue
            seen.add(uid)
            people.append({"userId": uid, "displayName": _name(item.get("displayName") or "", uid)})
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO rooms (id, tenant_id, name, creator_id, created_at) VALUES (?,?,?,?,?)",
                (room_id, tenant_id, title, user_id, now),
            )
            conn.executemany(
                "INSERT INTO members (room_id, user_id, display_name, created_at) VALUES (?,?,?,?)",
                [(room_id, person["userId"], person["displayName"], now) for person in people],
            )
        room = self.get_room(tenant_id, user_id, room_id)
        if room is None:
            raise TalkError(500, "部屋を作れませんでした")
        return room

    def rename_room(self, tenant_id: str, user_id: str, room_id: str, name: str) -> dict[str, Any]:
        title = (name or "").strip()
        if not title:
            raise TalkError(400, "部屋の名前を入力してください")
        if len(title) > 80:
            raise TalkError(400, "部屋の名前は80文字までです")
        with self._connect() as conn:
            row = self._member_room(conn, tenant_id, user_id, room_id)
            if row is None:
                raise TalkError(404, "部屋が見つかりません")
            if row["creator_id"] != user_id:
                raise TalkError(403, "部屋の名前を変えられるのは作成者だけです")
            conn.execute("UPDATE rooms SET name = ? WHERE id = ?", (title, room_id))
        room = self.get_room(tenant_id, user_id, room_id)
        if room is None:
            raise TalkError(404, "部屋が見つかりません")
        return room

    def list_rooms(self, tenant_id: str, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.*, m.display_name,
                    (SELECT COUNT(*) FROM members mm WHERE mm.room_id = r.id) AS member_count,
                    (SELECT COUNT(*) FROM messages msg
                        WHERE msg.room_id = r.id AND msg.author_id != ?
                        AND msg.created_at > COALESCE(
                            (SELECT read_at FROM reads WHERE room_id = r.id AND user_id = ?),
                            ''
                        )
                    ) AS unread
                FROM rooms r
                JOIN members m ON m.room_id = r.id AND m.user_id = ?
                WHERE r.tenant_id = ?
                ORDER BY r.created_at DESC
                """,
                (user_id, user_id, user_id, tenant_id),
            ).fetchall()
            rooms = []
            for row in rows:
                last = conn.execute(
                    "SELECT body, stamp_id, kind, author_name, created_at, deleted_at FROM messages"
                    " WHERE room_id = ? ORDER BY created_at DESC LIMIT 1",
                    (row["id"],),
                ).fetchone()
                preview = ""
                if last:
                    if last["deleted_at"]:
                        preview = "削除しました"
                    else:
                        preview = stamp_label(last["stamp_id"]) or (last["body"] or "")
                        if last["kind"] == "file" and not preview:
                            preview = "添付"
                rooms.append(
                    {
                        "id": row["id"],
                        "name": row["name"],
                        "creatorId": row["creator_id"],
                        "createdAt": row["created_at"],
                        "memberCount": row["member_count"],
                        "unread": row["unread"],
                        "preview": preview[:80],
                    }
                )
            return rooms

    def get_room(self, tenant_id: str, user_id: str, room_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = self._member_room(conn, tenant_id, user_id, room_id)
            if row is None:
                return None
            members = conn.execute(
                "SELECT user_id, display_name FROM members WHERE room_id = ? ORDER BY created_at",
                (room_id,),
            ).fetchall()
            return {
                "id": row["id"],
                "name": row["name"],
                "creatorId": row["creator_id"],
                "createdAt": row["created_at"],
                "bridgeGateway": row["bridge_gateway"] or "",
                "members": [
                    {"userId": item["user_id"], "displayName": item["display_name"]} for item in members
                ],
            }

    def delete_room(self, tenant_id: str, user_id: str, room_id: str) -> None:
        with self._connect() as conn:
            row = self._member_room(conn, tenant_id, user_id, room_id)
            if row is None:
                raise TalkError(404, "部屋が見つかりません")
            if row["creator_id"] != user_id:
                raise TalkError(403, "部屋を削除できるのは作成者だけです")
            conn.execute("DELETE FROM mentions WHERE message_id IN (SELECT id FROM messages WHERE room_id = ?)", (room_id,))
            conn.execute("DELETE FROM reactions WHERE message_id IN (SELECT id FROM messages WHERE room_id = ?)", (room_id,))
            conn.execute("DELETE FROM attachments WHERE room_id = ?", (room_id,))
            conn.execute("DELETE FROM proposals WHERE room_id = ?", (room_id,))
            conn.execute("DELETE FROM messages WHERE room_id = ?", (room_id,))
            conn.execute("DELETE FROM reads WHERE room_id = ?", (room_id,))
            conn.execute("DELETE FROM members WHERE room_id = ?", (room_id,))
            conn.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
        shutil.rmtree(self._room_dir(room_id), ignore_errors=True)

    def set_bridge(self, tenant_id: str, user_id: str, room_id: str, gateway: str) -> dict[str, Any]:
        """作成者だけが、部屋を一つの接続先へ結ぶ。空なら外す。"""
        name = (gateway or "").strip()
        with self._connect() as conn:
            row = self._member_room(conn, tenant_id, user_id, room_id)
            if row is None:
                raise TalkError(404, "部屋が見つかりません")
            if row["creator_id"] != user_id:
                raise TalkError(403, "ほかのチャットとつなげるのは作成者だけです")
            if name:
                taken = conn.execute(
                    "SELECT id FROM rooms WHERE bridge_gateway = ? AND id != ?",
                    (name, room_id),
                ).fetchone()
                if taken:
                    raise TalkError(400, "その接続先は別の部屋で使っています")
            conn.execute("UPDATE rooms SET bridge_gateway = ? WHERE id = ?", (name, room_id))
        room = self.get_room(tenant_id, user_id, room_id)
        if room is None:
            raise TalkError(404, "部屋が見つかりません")
        return room

    def room_gateway(self, room_id: str) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT bridge_gateway FROM rooms WHERE id = ?", (room_id,)).fetchone()
            if row is None:
                return ""
            return str(row["bridge_gateway"] or "")

    def accept_bridge(
        self, *, gateway: str, username: str, remote_id: str, text: str
    ) -> list[dict[str, Any]]:
        """外から来た本文を、つながっている部屋へ残す。メンバーにはしない。"""
        name = (gateway or "").strip()
        body = (text or "").replace("\r\n", "\n").strip()
        if not name or not body:
            return []
        body = body[:MAX_BODY]
        author_name = _name(username, "ほかのチャット")
        author_id = _bridge_author(name, remote_id)
        now = _now()
        saved: list[tuple[str, str]] = []
        with self._connect() as conn:
            rooms = conn.execute(
                "SELECT id FROM rooms WHERE bridge_gateway = ?",
                (name,),
            ).fetchall()
            for room in rooms:
                message_id = _id()
                conn.execute(
                    "INSERT INTO messages (id, room_id, kind, author_id, author_name, body, stamp_id, created_at, origin)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (message_id, room["id"], "text", author_id, author_name, body, "", now, "bridge"),
                )
                saved.append((room["id"], message_id))
        return [{"roomId": room_id, "id": message_id} for room_id, message_id in saved]

    def add_member(
        self,
        tenant_id: str,
        user_id: str,
        room_id: str,
        member_id: str,
        display_name: str,
    ) -> dict[str, Any]:
        member_id = (member_id or "").strip()
        if not member_id or member_id == AGENT_ID:
            raise TalkError(400, "メンバーを指定してください")
        with self._connect() as conn:
            row = self._member_room(conn, tenant_id, user_id, room_id)
            if row is None:
                raise TalkError(404, "部屋が見つかりません")
            if row["creator_id"] != user_id:
                raise TalkError(403, "メンバーを変更できるのは作成者だけです")
            exists = conn.execute(
                "SELECT 1 FROM members WHERE room_id = ? AND user_id = ?",
                (room_id, member_id),
            ).fetchone()
            if exists:
                raise TalkError(400, "すでにメンバーです")
            conn.execute(
                "INSERT INTO members (room_id, user_id, display_name, created_at) VALUES (?,?,?,?)",
                (room_id, member_id, _name(display_name, member_id), _now()),
            )
        room = self.get_room(tenant_id, user_id, room_id)
        if room is None:
            raise TalkError(404, "部屋が見つかりません")
        return room

    def remove_member(self, tenant_id: str, user_id: str, room_id: str, member_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = self._member_room(conn, tenant_id, user_id, room_id)
            if row is None:
                raise TalkError(404, "部屋が見つかりません")
            if row["creator_id"] != user_id:
                raise TalkError(403, "メンバーを変更できるのは作成者だけです")
            if member_id == row["creator_id"]:
                raise TalkError(400, "作成者は外せません")
            conn.execute(
                "DELETE FROM members WHERE room_id = ? AND user_id = ?",
                (room_id, member_id),
            )
        room = self.get_room(tenant_id, user_id, room_id)
        if room is None:
            raise TalkError(404, "部屋が見つかりません")
        return room

    def post_message(
        self,
        *,
        tenant_id: str,
        user_id: str,
        display_name: str,
        room_id: str,
        body: str = "",
        stamp_id: str = "",
        mention_ids: list[str] | None = None,
        files: list[dict[str, Any]] | None = None,
        searching: bool = False,
    ) -> dict[str, Any]:
        text = (body or "").replace("\r\n", "\n").strip()
        if len(text) > MAX_BODY:
            raise TalkError(400, f"本文は{MAX_BODY}文字までです")
        stamp = (stamp_id or "").strip()
        blobs = list(files or [])
        if stamp and blobs:
            raise TalkError(400, "スタンプと添付は同時に送れません")
        if stamp and not stamp_label(stamp):
            raise TalkError(400, "そのスタンプはありません")
        sizes = []
        for item in blobs:
            data = item.get("data") or b""
            if not isinstance(data, (bytes, bytearray)) or not data:
                raise TalkError(400, "添付の中身が空です")
            sizes.append(len(data))
        size_error = check_attachment_sizes(sizes)
        if size_error:
            raise TalkError(400, size_error)
        if not text and not stamp and not blobs:
            raise TalkError(400, "本文を入力してください")
        if stamp:
            kind = "stamp"
        elif blobs and not text:
            kind = "file"
        else:
            kind = "text"
        with self._connect() as conn:
            row = self._member_room(conn, tenant_id, user_id, room_id)
            if row is None:
                raise TalkError(404, "部屋が見つかりません")
            member_ids = {
                item["user_id"]
                for item in conn.execute(
                    "SELECT user_id FROM members WHERE room_id = ?", (room_id,)
                ).fetchall()
            }
            mentions = []
            for raw in mention_ids or []:
                uid = str(raw or "").strip()
                if uid == AGENT_ID or uid in member_ids:
                    if uid and uid not in mentions:
                        mentions.append(uid)
            message_id = _id()
            now = _now()
            conn.execute(
                "INSERT INTO messages (id, room_id, kind, author_id, author_name, body, stamp_id, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (message_id, room_id, kind, user_id, _name(display_name, user_id), text, stamp, now),
            )
            if mentions:
                conn.executemany(
                    "INSERT INTO mentions (message_id, user_id) VALUES (?,?)",
                    [(message_id, uid) for uid in mentions],
                )
            scan_parts = [text]
            for item in blobs:
                filename = safe_filename(str(item.get("filename") or "file"))
                data = bytes(item.get("data") or b"")
                scan_parts.append(filename)
                stored = f"{_id()}_{filename}"
                path = self._room_dir(room_id) / stored
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(bytes(data))
                conn.execute(
                    "INSERT INTO attachments (id, message_id, room_id, filename, stored_name, size, media_type)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (
                        _id(),
                        message_id,
                        room_id,
                        filename,
                        stored,
                        len(data),
                        str(item.get("mediaType") or "")[:120],
                    ),
                )
        message = self._one_message(tenant_id, user_id, room_id, message_id)
        if message is None:
            raise TalkError(500, "発言を保存できませんでした")
        if AGENT_ID in mentions:
            self.note_agent(room_id, searching=searching)
        message["agentRequested"] = AGENT_ID in mentions
        message["scanText"] = "\n".join(part for part in scan_parts if part)
        return message

    def list_messages(
        self, tenant_id: str, user_id: str, room_id: str, *, limit: int = 200
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit or 200), 200))
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            rows = conn.execute(
                "SELECT * FROM messages WHERE room_id = ? ORDER BY created_at DESC LIMIT ?",
                (room_id, limit),
            ).fetchall()
            rows = list(reversed(rows))
            return [self._public_message(conn, row, user_id) for row in rows]

    def mark_read(self, tenant_id: str, user_id: str, room_id: str) -> None:
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            conn.execute(
                "INSERT INTO reads (room_id, user_id, read_at) VALUES (?,?,?)"
                " ON CONFLICT(room_id, user_id) DO UPDATE SET read_at = excluded.read_at",
                (room_id, user_id, _now()),
            )

    def set_reaction(
        self, tenant_id: str, user_id: str, room_id: str, message_id: str, stamp_id: str
    ) -> dict[str, Any]:
        stamp = (stamp_id or "").strip()
        if not stamp_label(stamp):
            raise TalkError(400, "そのスタンプはありません")
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            message = conn.execute(
                "SELECT id, deleted_at FROM messages WHERE id = ? AND room_id = ?",
                (message_id, room_id),
            ).fetchone()
            if message is None:
                raise TalkError(404, "発言が見つかりません")
            if message["deleted_at"]:
                raise TalkError(400, "削除した発言には反応できません")
            current = conn.execute(
                "SELECT stamp_id FROM reactions WHERE message_id = ? AND user_id = ?",
                (message_id, user_id),
            ).fetchone()
            if current and current["stamp_id"] == stamp:
                conn.execute(
                    "DELETE FROM reactions WHERE message_id = ? AND user_id = ?",
                    (message_id, user_id),
                )
            else:
                conn.execute(
                    "INSERT INTO reactions (message_id, user_id, stamp_id) VALUES (?,?,?)"
                    " ON CONFLICT(message_id, user_id) DO UPDATE SET stamp_id = excluded.stamp_id",
                    (message_id, user_id, stamp),
                )
        found = self._one_message(tenant_id, user_id, room_id, message_id)
        if found is None:
            raise TalkError(404, "発言が見つかりません")
        return found

    def attachment_path(
        self, tenant_id: str, user_id: str, room_id: str, attachment_id: str
    ) -> tuple[Path, str]:
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            row = conn.execute(
                "SELECT * FROM attachments WHERE id = ? AND room_id = ?",
                (attachment_id, room_id),
            ).fetchone()
            if row is None:
                raise TalkError(404, "添付が見つかりません")
            path = self._room_dir(room_id) / row["stored_name"]
            if not path.is_file():
                raise TalkError(404, "添付が見つかりません")
            return path, row["filename"]

    def delete_message(
        self, tenant_id: str, user_id: str, room_id: str, message_id: str
    ) -> dict[str, Any]:
        """書いた人だけが消せる。本文と添付は捨て、削除したことだけを残す。"""
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            row = conn.execute(
                "SELECT * FROM messages WHERE id = ? AND room_id = ?",
                (message_id, room_id),
            ).fetchone()
            if row is None:
                raise TalkError(404, "発言が見つかりません")
            if row["author_id"] != user_id:
                raise TalkError(403, "自分の発言だけ削除できます")
            stored = [
                item["stored_name"]
                for item in conn.execute(
                    "SELECT stored_name FROM attachments WHERE message_id = ?",
                    (message_id,),
                ).fetchall()
            ]
            if not row["deleted_at"]:
                conn.execute(
                    "UPDATE messages SET body = '', stamp_id = '', deleted_at = ? WHERE id = ?",
                    (_now(), message_id),
                )
                conn.execute("DELETE FROM mentions WHERE message_id = ?", (message_id,))
                conn.execute("DELETE FROM reactions WHERE message_id = ?", (message_id,))
                conn.execute("DELETE FROM attachments WHERE message_id = ?", (message_id,))
        if not row["deleted_at"]:
            for name in stored:
                path = self._room_dir(room_id) / name
                if path.is_file():
                    path.unlink()
        message = self._one_message(tenant_id, user_id, room_id, message_id)
        if message is None:
            raise TalkError(404, "発言が見つかりません")
        return message

    def add_agent_message(
        self,
        *,
        tenant_id: str,
        user_id: str,
        room_id: str,
        body: str,
        proposal: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        text = (body or "").strip()
        if not text:
            raise TalkError(400, "エージェントの返答が空です")
        kind = ""
        payload: dict[str, Any] = {}
        if proposal:
            kind = str(proposal.get("kind") or "")
            raw_payload = proposal.get("payload")
            if kind not in PROPOSAL_KINDS or not isinstance(raw_payload, dict):
                raise TalkError(400, "提案の形式が不正です")
            payload = raw_payload
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            message_id = _id()
            now = _now()
            conn.execute(
                "INSERT INTO messages (id, room_id, kind, author_id, author_name, body, stamp_id, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (message_id, room_id, "agent", AGENT_ID, AGENT_NAME, text[:MAX_BODY], "", now),
            )
            if kind:
                conn.execute(
                    "INSERT INTO proposals (id, room_id, message_id, kind, payload_json, status,"
                    " asked_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    ( _id(), room_id, message_id, kind, json.dumps(payload, ensure_ascii=False), "pending", user_id, now),
                )
        message = self._one_message(tenant_id, user_id, room_id, message_id)
        if message is None:
            raise TalkError(500, "返答を保存できませんでした")
        return message

    def note_typing(
        self,
        tenant_id: str,
        user_id: str,
        room_id: str,
        display_name: str,
        *,
        now: float | None = None,
    ) -> None:
        clock = time.monotonic() if now is None else now
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
        room = _typing.setdefault(room_id, {})
        room[user_id] = (_name(display_name, user_id), clock + _TYPING_SECONDS)

    def note_agent(self, room_id: str, *, now: float | None = None, searching: bool = False) -> None:
        clock = time.monotonic() if now is None else now
        _agent_count[room_id] = _agent_count.get(room_id, 0) + 1
        if searching:
            _agent_search[room_id] = _agent_search.get(room_id, 0) + 1
        _agent_until[room_id] = clock + _AGENT_SECONDS

    def clear_agent(self, room_id: str, *, searching: bool = False) -> None:
        if searching:
            left = _agent_search.get(room_id, 0) - 1
            if left <= 0:
                _agent_search.pop(room_id, None)
            else:
                _agent_search[room_id] = left
        count = _agent_count.get(room_id, 0) - 1
        if count <= 0:
            _agent_count.pop(room_id, None)
            _agent_until.pop(room_id, None)
            _agent_search.pop(room_id, None)
        else:
            _agent_count[room_id] = count

    def presence(
        self,
        tenant_id: str,
        user_id: str,
        room_id: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        clock = time.monotonic() if now is None else now
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
        typing = []
        room = _typing.get(room_id) or {}
        for uid, (name, until) in list(room.items()):
            if until < clock:
                room.pop(uid, None)
                continue
            if uid == user_id:
                continue
            typing.append({"userId": uid, "displayName": name})
        if _agent_until.get(room_id, 0) <= clock:
            _agent_count.pop(room_id, None)
            _agent_until.pop(room_id, None)
            _agent_search.pop(room_id, None)
        composing = _agent_count.get(room_id, 0) > 0
        return {
            "typing": typing,
            "agentComposing": composing,
            "agentSearching": composing and _agent_search.get(room_id, 0) > 0,
        }

    def update_proposal(
        self, tenant_id: str, user_id: str, room_id: str, proposal_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            row = self._proposal(conn, room_id, proposal_id)
            if row is None:
                raise TalkError(404, "提案が見つかりません")
            if row["status"] != "pending":
                raise TalkError(400, "確認済みの提案は直せません")
            conn.execute(
                "UPDATE proposals SET payload_json = ? WHERE id = ?",
                (json.dumps(payload, ensure_ascii=False), proposal_id),
            )
        return self._proposal_public(self._reload_proposal(room_id, proposal_id))

    def cancel_proposal(
        self, tenant_id: str, user_id: str, room_id: str, proposal_id: str
    ) -> dict[str, Any]:
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            row = self._proposal(conn, room_id, proposal_id)
            if row is None:
                raise TalkError(404, "提案が見つかりません")
            if row["status"] != "pending":
                raise TalkError(400, "この提案は取り消せません")
            conn.execute(
                "UPDATE proposals SET status = 'cancelled', confirmed_by = ? WHERE id = ?",
                (user_id, proposal_id),
            )
        return self._proposal_public(self._reload_proposal(room_id, proposal_id))

    def begin_confirm(
        self,
        tenant_id: str,
        user_id: str,
        room_id: str,
        proposal_id: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            row = self._proposal(conn, room_id, proposal_id)
            if row is None:
                raise TalkError(404, "提案が見つかりません")
            if payload is not None:
                conn.execute(
                    "UPDATE proposals SET payload_json = ? WHERE id = ? AND status = 'pending'",
                    (json.dumps(payload, ensure_ascii=False), proposal_id),
                )
            cur = conn.execute(
                "UPDATE proposals SET status = 'confirming', confirmed_by = ?"
                " WHERE id = ? AND status = 'pending'",
                (user_id, proposal_id),
            )
            if cur.rowcount != 1:
                raise TalkError(409, "この提案はすでに処理されています")
        return self._proposal_public(self._reload_proposal(room_id, proposal_id))

    def finish_confirm(
        self,
        tenant_id: str,
        user_id: str,
        room_id: str,
        proposal_id: str,
        target_id: str,
        summary: str,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            row = self._proposal(conn, room_id, proposal_id)
            if row is None:
                raise TalkError(404, "提案が見つかりません")
            if row["status"] == "done":
                return self._proposal_public(row)
            if row["status"] != "confirming":
                raise TalkError(409, "この提案は登録できません")
            now = _now()
            conn.execute(
                "UPDATE proposals SET status = 'done', target_id = ?, summary = ? WHERE id = ?",
                (target_id[:80], summary[:500], proposal_id),
            )
            conn.execute(
                "INSERT INTO messages (id, room_id, kind, author_id, author_name, body, stamp_id, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (_id(), room_id, "system", AGENT_ID, AGENT_NAME, summary[:MAX_BODY], "", now),
            )
        return self._proposal_public(self._reload_proposal(room_id, proposal_id))

    def abort_confirm(self, tenant_id: str, user_id: str, room_id: str, proposal_id: str) -> None:
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            conn.execute(
                "UPDATE proposals SET status = 'pending', confirmed_by = ''"
                " WHERE id = ? AND room_id = ? AND status = 'confirming'",
                (proposal_id, room_id),
            )

    def get_proposal(
        self, tenant_id: str, user_id: str, room_id: str, proposal_id: str
    ) -> dict[str, Any]:
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            row = self._proposal(conn, room_id, proposal_id)
            if row is None:
                raise TalkError(404, "提案が見つかりません")
            return self._proposal_public(row)

    def add_bookmark(self, tenant_id: str, user_id: str, room_id: str, message_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                raise TalkError(404, "部屋が見つかりません")
            row = conn.execute(
                "SELECT deleted_at FROM messages WHERE id = ? AND room_id = ?",
                (message_id, room_id),
            ).fetchone()
            if row is None:
                raise TalkError(404, "発言が見つかりません")
            if row["deleted_at"]:
                raise TalkError(409, "削除した発言はブックマークできません")
            conn.execute(
                """
                INSERT INTO bookmarks (user_id, tenant_id, room_id, message_id, created_at)
                VALUES (?,?,?,?,?)
                ON CONFLICT(user_id, message_id) DO NOTHING
                """,
                (user_id, tenant_id, room_id, message_id, _now()),
            )
        return {"ok": True}

    def remove_bookmark(self, tenant_id: str, user_id: str, message_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM bookmarks WHERE user_id = ? AND tenant_id = ? AND message_id = ?",
                (user_id, tenant_id, message_id),
            )
        return {"ok": True}

    def list_bookmarks(self, tenant_id: str, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT b.message_id, b.room_id, b.created_at, r.name AS room_name,
                       m.author_name, m.body, m.kind, m.stamp_id, m.deleted_at
                FROM bookmarks b
                JOIN rooms r ON r.id = b.room_id AND r.tenant_id = ?
                JOIN members mem ON mem.room_id = b.room_id AND mem.user_id = ?
                JOIN messages m ON m.id = b.message_id AND m.room_id = b.room_id
                WHERE b.user_id = ? AND b.tenant_id = ?
                ORDER BY b.created_at DESC
                """,
                (tenant_id, user_id, user_id, tenant_id),
            ).fetchall()
        items = []
        for row in rows:
            deleted = bool(row["deleted_at"])
            if deleted:
                preview = "削除しました"
            elif row["kind"] == "stamp":
                preview = stamp_label(row["stamp_id"]) or "スタンプ"
            else:
                preview = str(row["body"] or "").replace("\n", " ").strip()[:80]
            items.append(
                {
                    "messageId": row["message_id"],
                    "roomId": row["room_id"],
                    "roomName": row["room_name"],
                    "authorName": row["author_name"],
                    "preview": preview,
                    "createdAt": row["created_at"],
                    "deleted": deleted,
                }
            )
        return items

    def _room_dir(self, room_id: str) -> Path:
        return Path(self.files_dir) / room_id

    def _member_room(
        self, conn: sqlite3.Connection, tenant_id: str, user_id: str, room_id: str
    ) -> sqlite3.Row | None:
        return conn.execute(
            """
            SELECT r.* FROM rooms r
            JOIN members m ON m.room_id = r.id AND m.user_id = ?
            WHERE r.id = ? AND r.tenant_id = ?
            """,
            (user_id, room_id, tenant_id),
        ).fetchone()

    def _proposal(self, conn: sqlite3.Connection, room_id: str, proposal_id: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM proposals WHERE id = ? AND room_id = ?",
            (proposal_id, room_id),
        ).fetchone()

    def _reload_proposal(self, room_id: str, proposal_id: str) -> sqlite3.Row:
        with self._connect() as conn:
            row = self._proposal(conn, room_id, proposal_id)
            if row is None:
                raise TalkError(404, "提案が見つかりません")
            return row

    def _one_message(
        self, tenant_id: str, user_id: str, room_id: str, message_id: str
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            if self._member_room(conn, tenant_id, user_id, room_id) is None:
                return None
            row = conn.execute(
                "SELECT * FROM messages WHERE id = ? AND room_id = ?",
                (message_id, room_id),
            ).fetchone()
            if row is None:
                return None
            return self._public_message(conn, row, user_id)

    def _public_message(
        self, conn: sqlite3.Connection, row: sqlite3.Row, viewer_id: str
    ) -> dict[str, Any]:
        deleted = bool(row["deleted_at"])
        mentions = [] if deleted else [
            item["user_id"]
            for item in conn.execute(
                "SELECT user_id FROM mentions WHERE message_id = ? ORDER BY user_id",
                (row["id"],),
            ).fetchall()
        ]
        reactions = [] if deleted else [
            {"userId": item["user_id"], "stampId": item["stamp_id"]}
            for item in conn.execute(
                "SELECT user_id, stamp_id FROM reactions WHERE message_id = ? ORDER BY user_id",
                (row["id"],),
            ).fetchall()
        ]
        attachments = [] if deleted else [
            {
                "id": item["id"],
                "filename": item["filename"],
                "size": item["size"],
                "mediaType": item["media_type"],
            }
            for item in conn.execute(
                "SELECT * FROM attachments WHERE message_id = ? ORDER BY filename",
                (row["id"],),
            ).fetchall()
        ]
        proposal_row = None if deleted else conn.execute(
            "SELECT * FROM proposals WHERE message_id = ?",
            (row["id"],),
        ).fetchone()
        return {
            "id": row["id"],
            "roomId": row["room_id"],
            "kind": row["kind"],
            "authorId": row["author_id"],
            "authorName": row["author_name"],
            "body": "" if deleted else row["body"],
            "stampId": "" if deleted else row["stamp_id"],
            "stampLabel": "" if deleted else stamp_label(row["stamp_id"]),
            "createdAt": row["created_at"],
            "deleted": deleted,
            "mine": row["author_id"] == viewer_id,
            "mentions": mentions,
            "reactions": reactions,
            "attachments": attachments,
            "proposal": self._proposal_public(proposal_row) if proposal_row else None,
            "bridged": _origin(row) == "bridge",
        }

    def _proposal_public(self, row: sqlite3.Row) -> dict[str, Any]:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except json.JSONDecodeError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        return {
            "id": row["id"],
            "roomId": row["room_id"],
            "messageId": row["message_id"],
            "kind": row["kind"],
            "payload": payload,
            "status": row["status"],
            "askedBy": row["asked_by"],
            "confirmedBy": row["confirmed_by"],
            "targetId": row["target_id"],
            "summary": row["summary"],
        }


def _name(display_name: str, user_id: str) -> str:
    text = (display_name or "").replace("\n", " ").strip()
    return (text or user_id)[:80]


def _origin(row: sqlite3.Row) -> str:
    if "origin" not in row.keys():
        return "local"
    return str(row["origin"] or "local")


def _bridge_author(gateway: str, remote_id: str) -> str:
    raw = f"{gateway}:{remote_id or 'anon'}"
    safe = "".join(ch if ch.isalnum() or ch in "._:-@" else "-" for ch in raw)[:100]
    return f"bridge:{safe}"


_STORE: Store | None = None


def get_store() -> Store:
    global _STORE
    if _STORE is None:
        _STORE = Store(
            os.environ.get("TALK_DB_PATH", "/data/talk.db"),
            os.environ.get("TALK_FILES_DIR", "/data/files"),
        )
    return _STORE
