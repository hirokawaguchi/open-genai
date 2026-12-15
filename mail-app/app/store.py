"""棟と利用者ごとのメールアカウント。パスワードは暗号化したまま保存する。"""

from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet

from .crypto import CryptoError, decrypt, encrypt, load_fernet

MAX_ACCOUNTS = 5


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _mode(value: object) -> str:
    mode = str(value or "file")
    if mode not in {"file", "link"}:
        raise ValueError("添付の送り方が不正です")
    return mode


def _public(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "label": row["label"],
        "email": row["email"],
        "username": row["username"],
        "imapHost": row["imap_host"],
        "imapPort": row["imap_port"],
        "imapSecurity": row["imap_security"],
        "smtpHost": row["smtp_host"],
        "smtpPort": row["smtp_port"],
        "smtpSecurity": row["smtp_security"],
        "attachmentMode": row["attachment_mode"] if "attachment_mode" in row.keys() else "file",
    }


class Store:
    def __init__(self, path: str, fernet: Fernet):
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._fernet = fernet
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                label TEXT NOT NULL,
                email TEXT NOT NULL,
                username TEXT NOT NULL,
                imap_host TEXT NOT NULL,
                imap_port INTEGER NOT NULL,
                imap_security TEXT NOT NULL,
                smtp_host TEXT NOT NULL,
                smtp_port INTEGER NOT NULL,
                smtp_security TEXT NOT NULL,
                attachment_mode TEXT NOT NULL DEFAULT 'file',
                password_enc TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_accounts_owner
                ON accounts(tenant_id, user_id);
            CREATE TABLE IF NOT EXISTS sends (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        self._ensure_columns()
        self._conn.commit()

    def _ensure_columns(self) -> None:
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(accounts)")}
        if columns and "attachment_mode" not in columns:
            self._conn.execute(
                "ALTER TABLE accounts ADD COLUMN attachment_mode TEXT NOT NULL DEFAULT 'file'"
            )

    def list_accounts(self, tenant_id: str, user_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM accounts
                WHERE tenant_id = ? AND user_id = ?
                ORDER BY created_at
                """,
                (tenant_id, user_id),
            ).fetchall()
        return [_public(row) for row in rows]

    def get(self, tenant_id: str, user_id: str, account_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM accounts
                WHERE id = ? AND tenant_id = ? AND user_id = ?
                """,
                (account_id, tenant_id, user_id),
            ).fetchone()
        if row is None:
            return None
        data = _public(row)
        data["password"] = decrypt(self._fernet, row["password_enc"])
        return data

    def create(self, tenant_id: str, user_id: str, fields: dict, password: str) -> dict:
        with self._lock:
            count = self._conn.execute(
                "SELECT COUNT(*) AS n FROM accounts WHERE tenant_id = ? AND user_id = ?",
                (tenant_id, user_id),
            ).fetchone()["n"]
            if count >= MAX_ACCOUNTS:
                raise ValueError(f"アカウントは{MAX_ACCOUNTS}件までです")
            now = _now()
            account_id = str(uuid.uuid4())
            self._conn.execute(
                """
                INSERT INTO accounts (
                    id, tenant_id, user_id, label, email, username,
                    imap_host, imap_port, imap_security,
                    smtp_host, smtp_port, smtp_security, attachment_mode,
                    password_enc, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    account_id,
                    tenant_id,
                    user_id,
                    fields["label"],
                    fields["email"],
                    fields["username"],
                    fields["imap_host"],
                    fields["imap_port"],
                    fields["imap_security"],
                    fields["smtp_host"],
                    fields["smtp_port"],
                    fields["smtp_security"],
                    _mode(fields.get("attachment_mode")),
                    encrypt(self._fernet, password),
                    now,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return _public(row)

    def update(
        self,
        tenant_id: str,
        user_id: str,
        account_id: str,
        fields: dict,
        password: str | None,
    ) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM accounts
                WHERE id = ? AND tenant_id = ? AND user_id = ?
                """,
                (account_id, tenant_id, user_id),
            ).fetchone()
            if row is None:
                return None
            token = encrypt(self._fernet, password) if password else row["password_enc"]
            now = _now()
            current_mode = row["attachment_mode"] if "attachment_mode" in row.keys() else "file"
            mode = _mode(fields["attachment_mode"]) if fields.get("attachment_mode") else _mode(current_mode)
            self._conn.execute(
                """
                UPDATE accounts SET
                    label = ?, email = ?, username = ?,
                    imap_host = ?, imap_port = ?, imap_security = ?,
                    smtp_host = ?, smtp_port = ?, smtp_security = ?,
                    attachment_mode = ?, password_enc = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    fields["label"],
                    fields["email"],
                    fields["username"],
                    fields["imap_host"],
                    fields["imap_port"],
                    fields["imap_security"],
                    fields["smtp_host"],
                    fields["smtp_port"],
                    fields["smtp_security"],
                    mode,
                    token,
                    now,
                    account_id,
                ),
            )
            self._conn.commit()
            saved = self._conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return _public(saved)

    def delete(self, tenant_id: str, user_id: str, account_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM accounts WHERE id = ? AND tenant_id = ? AND user_id = ?",
                (account_id, tenant_id, user_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def send_count(self, tenant_id: str, user_id: str, window: timedelta) -> int:
        since = (datetime.now(timezone.utc) - window).isoformat()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*) AS n FROM sends
                WHERE tenant_id = ? AND user_id = ? AND created_at >= ?
                """,
                (tenant_id, user_id, since),
            ).fetchone()
        return int(row["n"])

    def record_send(self, tenant_id: str, user_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO sends (tenant_id, user_id, created_at) VALUES (?, ?, ?)",
                (tenant_id, user_id, _now()),
            )
            self._conn.commit()


_store: Store | None = None


def get_store() -> Store:
    global _store
    if _store is None:
        path = os.environ.get("MAIL_DB_PATH", "/data/mail.db")
        key_path = os.environ.get("MAIL_KEY_PATH", "/data/mail.key")
        _store = Store(path, load_fernet(key_path))
    return _store


def reset_store() -> None:
    global _store
    _store = None


__all__ = ["CryptoError", "MAX_ACCOUNTS", "Store", "get_store", "reset_store"]
