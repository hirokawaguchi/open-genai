"""IMAP と SMTP。接続は要求のあいだだけ開き、認証失敗はやり直さない。"""

from __future__ import annotations

import base64
import binascii
import imaplib
import os
import re
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from . import guard
from .textutil import (
    attachment_bytes,
    date_iso,
    decode_mailbox,
    decode_mime,
    folder_label,
    imap_utf7_encode,
    parse_message,
    special_of,
)

PAGE_SIZE = 40
_MAX_MESSAGE = 20 * 1024 * 1024
_MAX_ATTACHMENT = 15 * 1024 * 1024
_LIST_LINE = re.compile(rb"\((?P<flags>[^)]*)\)\s+(?P<delim>NIL|\".*?\")\s+(?P<name>.+)$")
_UID = re.compile(r"UID (\d+)")
_FLAGS = re.compile(r"FLAGS \(([^)]*)\)")


class MailError(Exception):
    pass


def _timeout() -> float:
    return float(os.environ.get("MAIL_CONNECT_TIMEOUT", "60"))


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    cafile = (os.environ.get("MAIL_CA_FILE") or "").strip()
    if cafile:
        ctx.load_verify_locations(cafile=cafile)
    return ctx


def _safe_message(exc: Exception) -> str:
    text = str(exc).lower()
    if any(word in text for word in ("auth", "credential", "login", "authentication")):
        return "メールサーバがログインを拒否しました。パスワードを確認してください。"
    if "timed out" in text or "timeout" in text:
        return "メールサーバへの接続がタイムアウトしました。"
    if any(word in text for word in ("certificate", "ssl", "tls")):
        return "メールサーバの証明書を確認できませんでした。"
    return "メールサーバに接続できませんでした。"


class _PinnedIMAP4(imaplib.IMAP4):
    def __init__(self, host: str, port: int, pin: str, timeout: float):
        self._pin = pin
        super().__init__(host, port, timeout)

    def _create_socket(self, timeout):
        return socket.create_connection((self._pin, self.port), timeout)


class _PinnedIMAP4_SSL(imaplib.IMAP4_SSL):
    def __init__(self, host: str, port: int, pin: str, timeout: float):
        self._pin = pin
        super().__init__(host, port, ssl_context=_ssl_context(), timeout=timeout)

    def _create_socket(self, timeout):
        raw = socket.create_connection((self._pin, self.port), timeout)
        return self.ssl_context.wrap_socket(raw, server_hostname=self.host)


class _PinnedSMTP(smtplib.SMTP):
    def __init__(self, host: str, port: int, pin: str, timeout: float):
        self._pin = pin
        super().__init__(timeout=timeout)
        self._host = host
        self._port = port
        self.connect(host, port)

    def _get_socket(self, host, port, timeout):
        return socket.create_connection((self._pin, port), timeout)


class _PinnedSMTP_SSL(smtplib.SMTP_SSL):
    def __init__(self, host: str, port: int, pin: str, timeout: float):
        self._pin = pin
        super().__init__(host=host, port=port, timeout=timeout, context=_ssl_context())

    def _get_socket(self, host, port, timeout):
        raw = socket.create_connection((self._pin, port), timeout)
        return self.context.wrap_socket(raw, server_hostname=host)


def _open_imap(account: dict) -> imaplib.IMAP4:
    host = account["imapHost"]
    port = int(account["imapPort"])
    try:
        pin = guard.check_host(host, port)
        security = account["imapSecurity"]
        timeout = _timeout()
        if security == "ssl":
            conn: imaplib.IMAP4 = _PinnedIMAP4_SSL(host, port, pin, timeout)
        else:
            conn = _PinnedIMAP4(host, port, pin, timeout)
            if security == "starttls":
                conn.starttls(ssl_context=_ssl_context())
        conn.login(account["username"], account["password"])
        return conn
    except (guard.MailBlocked, MailError):
        raise
    except Exception as exc:
        print(f"[mail] imap failed: {type(exc).__name__}")
        raise MailError(_safe_message(exc)) from exc


def _close_imap(conn: imaplib.IMAP4) -> None:
    try:
        conn.logout()
    except Exception:
        try:
            conn.shutdown()
        except Exception:
            pass


def _encoded(name: str) -> str:
    return imap_utf7_encode(name)


def _select(conn: imaplib.IMAP4, folder: str) -> None:
    typ, _ = conn.select(_encoded(folder))
    if typ != "OK":
        raise MailError("フォルダを開けませんでした")


def _parse_list(line: bytes) -> dict | None:
    matched = _LIST_LINE.match(line.strip())
    if not matched:
        return None
    flags = matched.group("flags").decode("ascii", "replace")
    name = decode_mailbox(matched.group("name"))
    if not name:
        return None
    special = special_of(flags, name)
    return {"name": name, "special": special, "label": folder_label(name, special)}


def _sort_key(folder: dict) -> tuple:
    order = {"inbox": 0, "sent": 1, "drafts": 2, "trash": 3, "junk": 4, "archive": 5, "all": 6}
    return (order.get(folder["special"], 9), folder["label"])


def list_folders(account: dict) -> list[dict]:
    conn = _open_imap(account)
    try:
        typ, data = conn.list()
        if typ != "OK":
            raise MailError("フォルダ一覧を取得できませんでした")
        folders = []
        seen: set[str] = set()
        for line in data or []:
            if not isinstance(line, bytes):
                continue
            folder = _parse_list(line)
            if folder and folder["name"] not in seen:
                seen.add(folder["name"])
                folders.append(folder)
        if not any(item["special"] == "inbox" or item["name"].upper() == "INBOX" for item in folders):
            folders.append({"name": "INBOX", "special": "inbox", "label": "受信トレイ"})
        folders.sort(key=_sort_key)
        return folders
    finally:
        _close_imap(conn)


def _header_map(raw: bytes) -> dict[str, str]:
    from email import message_from_bytes

    msg = message_from_bytes(raw + b"\r\n")
    return {
        "subject": decode_mime(msg.get("Subject")),
        "from": decode_mime(msg.get("From")),
        "to": decode_mime(msg.get("To")),
        "date": date_iso(msg.get("Date")),
    }


def _mailbox_count(data) -> int:
    if not data or data[0] in (None, b"", ""):
        return 0
    raw = data[0]
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    try:
        return max(0, int(text.strip() or "0"))
    except ValueError:
        return 0


def _messages_from_fetch(fetched, order: list[str] | None = None) -> list[dict]:
    by_uid: dict[str, dict] = {}
    seen_order: list[str] = []
    for item in fetched or []:
        if not isinstance(item, tuple) or len(item) < 2:
            continue
        meta = item[0].decode("utf-8", "replace") if isinstance(item[0], bytes) else str(item[0])
        uid_match = _UID.search(meta)
        if not uid_match:
            continue
        flags = _FLAGS.search(meta)
        flag_text = flags.group(1) if flags else ""
        header = item[1] if isinstance(item[1], bytes) else b""
        fields = _header_map(header)
        uid = uid_match.group(1)
        by_uid[uid] = {
            "uid": uid,
            "subject": fields["subject"] or "（件名なし）",
            "from": fields["from"],
            "to": fields["to"],
            "date": fields["date"],
            "seen": "\\Seen" in flag_text,
            "flagged": "\\Flagged" in flag_text,
        }
        seen_order.append(uid)
    keys = order if order is not None else seen_order
    return [by_uid[key] for key in keys if key in by_uid]


def list_messages(account: dict, folder: str, query: str, offset: int) -> dict:
    conn = _open_imap(account)
    try:
        typ, selected = conn.select(_encoded(folder))
        if typ != "OK":
            raise MailError("フォルダを開けませんでした")
        if query.strip():
            conn.literal = query.encode("utf-8")
            typ, data = conn.uid("SEARCH", "CHARSET", "UTF-8", "TEXT")
            if typ != "OK":
                raise MailError("メール一覧を取得できませんでした")
            blob = data[0] if data else b""
            uids = blob.split() if isinstance(blob, bytes) else []
            uids = list(reversed(uids))
            total = len(uids)
            page = uids[offset : offset + PAGE_SIZE]
            messages: list[dict] = []
            if page:
                typ, fetched = conn.uid(
                    "FETCH",
                    b",".join(page),
                    "(UID FLAGS BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])",
                )
                if typ != "OK":
                    raise MailError("メール一覧を取得できませんでした")
                order = [uid.decode() if isinstance(uid, bytes) else str(uid) for uid in page]
                messages = _messages_from_fetch(fetched, order)
            return {"messages": messages, "total": total, "offset": offset}
        total = _mailbox_count(selected)
        end = total - max(0, offset)
        if end < 1:
            return {"messages": [], "total": total, "offset": offset}
        start = max(1, end - PAGE_SIZE + 1)
        typ, fetched = conn.fetch(
            f"{start}:{end}",
            "(UID FLAGS BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])",
        )
        if typ != "OK":
            raise MailError("メール一覧を取得できませんでした")
        messages = list(reversed(_messages_from_fetch(fetched)))
        return {"messages": messages, "total": total, "offset": offset}
    finally:
        _close_imap(conn)


def _fetch_raw(conn: imaplib.IMAP4, uid: str) -> bytes:
    typ, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
    if typ != "OK":
        raise MailError("メールを取得できませんでした")
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
            if len(item[1]) > _MAX_MESSAGE:
                raise MailError("メールが大きすぎます")
            return item[1]
    raise MailError("メールを取得できませんでした")


def get_message(account: dict, folder: str, uid: str) -> dict:
    conn = _open_imap(account)
    try:
        _select(conn, folder)
        raw = _fetch_raw(conn, uid)
        parsed = parse_message(raw)
        typ, flag_data = conn.uid("FETCH", uid, "(FLAGS)")
        flag_text = ""
        if typ == "OK":
            for item in flag_data or []:
                blob = item[0] if isinstance(item, tuple) else item
                if isinstance(blob, bytes):
                    flag_text += blob.decode("utf-8", "replace")
        seen = "\\Seen" in flag_text
        if not seen:
            conn.uid("STORE", uid, "+FLAGS", r"(\Seen)")
            seen = True
        parsed.update(
            {
                "uid": uid,
                "folder": folder,
                "seen": seen,
                "flagged": "\\Flagged" in flag_text,
            }
        )
        text = parsed.get("text") or ""
        parsed["snippet"] = text.replace("\n", " ")[:120]
        return parsed
    finally:
        _close_imap(conn)


def get_attachment(account: dict, folder: str, uid: str, index: int) -> tuple[str, str, bytes]:
    conn = _open_imap(account)
    try:
        _select(conn, folder)
        raw = _fetch_raw(conn, uid)
        found = attachment_bytes(raw, index)
        if not found:
            raise MailError("添付ファイルが見つかりません")
        filename, ctype, data = found
        if len(data) > _MAX_ATTACHMENT:
            raise MailError("添付ファイルが大きすぎます")
        return filename, ctype, data
    finally:
        _close_imap(conn)


def set_flags(account: dict, folder: str, uid: str, seen: bool | None, flagged: bool | None) -> None:
    conn = _open_imap(account)
    try:
        _select(conn, folder)
        if seen is not None:
            conn.uid("STORE", uid, "+FLAGS" if seen else "-FLAGS", r"(\Seen)")
        if flagged is not None:
            conn.uid("STORE", uid, "+FLAGS" if flagged else "-FLAGS", r"(\Flagged)")
    finally:
        _close_imap(conn)


def _expunge_uid(conn: imaplib.IMAP4, uid: str) -> None:
    try:
        typ, _ = conn.uid("EXPUNGE", uid)
        if typ == "OK":
            return
    except imaplib.IMAP4.error:
        pass
    conn.expunge()


def _move(conn: imaplib.IMAP4, uid: str, dest: str) -> None:
    encoded = _encoded(dest)
    try:
        typ, _ = conn.uid("MOVE", uid, encoded)
        if typ == "OK":
            return
    except imaplib.IMAP4.error:
        typ = "NO"
    copied, _ = conn.uid("COPY", uid, encoded)
    if copied != "OK":
        raise MailError("メールを移動できませんでした")
    conn.uid("STORE", uid, "+FLAGS", r"(\Deleted)")
    _expunge_uid(conn, uid)


def move_message(account: dict, folder: str, uid: str, dest: str) -> None:
    conn = _open_imap(account)
    try:
        _select(conn, folder)
        _move(conn, uid, dest)
    finally:
        _close_imap(conn)


def delete_message(account: dict, folder: str, uid: str) -> None:
    folders = list_folders(account)
    trash = next((item["name"] for item in folders if item["special"] == "trash"), "")
    current = next((item for item in folders if item["name"] == folder), None)
    in_trash = bool(current and current["special"] == "trash") or (trash and folder == trash)
    conn = _open_imap(account)
    try:
        _select(conn, folder)
        if trash and not in_trash:
            _move(conn, uid, trash)
            return
        conn.uid("STORE", uid, "+FLAGS", r"(\Deleted)")
        _expunge_uid(conn, uid)
    finally:
        _close_imap(conn)


def add_attachments(msg: EmailMessage, items: list[dict]) -> None:
    """送信メールへファイルを付ける。中身は保存しない。"""
    if len(items) > 5:
        raise MailError("添付ファイルは5件までです")
    total = 0
    for item in items:
        if not isinstance(item, dict):
            raise MailError("添付ファイルが不正です")
        try:
            data = base64.b64decode(str(item.get("data") or ""), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise MailError("添付ファイルが不正です") from exc
        if not data:
            raise MailError("添付ファイルが不正です")
        if len(data) > _MAX_ATTACHMENT:
            raise MailError("添付ファイルが大きすぎます")
        total += len(data)
        if total > _MAX_MESSAGE:
            raise MailError("メールが長すぎます")
        filename = str(item.get("filename") or "attachment").replace("\r", "").replace("\n", "")
        ctype = str(item.get("contentType") or "application/octet-stream")
        maintype, _, subtype = ctype.partition("/")
        if not subtype or any(ch in ctype for ch in "\r\n;"):
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename or "attachment")


def _sent_folder(account: dict) -> str:
    try:
        folders = list_folders(account)
    except MailError:
        return ""
    return next((item["name"] for item in folders if item["special"] == "sent"), "")


def send_message(account: dict, payload: dict) -> None:
    host = account["smtpHost"]
    port = int(account["smtpPort"])
    try:
        pin = guard.check_host(host, port)
    except guard.MailBlocked:
        raise
    msg = EmailMessage()
    label = account.get("label") or ""
    msg["From"] = formataddr((label, account["email"]))
    msg["To"] = ", ".join(payload["to"])
    if payload["cc"]:
        msg["Cc"] = ", ".join(payload["cc"])
    if payload["bcc"]:
        msg["Bcc"] = ", ".join(payload["bcc"])
    msg["Subject"] = payload["subject"]
    if payload.get("inReplyTo"):
        msg["In-Reply-To"] = payload["inReplyTo"]
    if payload.get("references"):
        msg["References"] = payload["references"]
    if not msg.get("Message-ID"):
        msg["Message-ID"] = make_msgid()
    msg.set_content(payload["body"] or "")
    add_attachments(msg, list(payload.get("attachments") or []))
    timeout = _timeout()
    security = account["smtpSecurity"]
    try:
        if security == "ssl":
            smtp: smtplib.SMTP = _PinnedSMTP_SSL(host, port, pin, timeout)
        else:
            smtp = _PinnedSMTP(host, port, pin, timeout)
            smtp.ehlo()
            if security == "starttls":
                smtp.starttls(context=_ssl_context())
                smtp.ehlo()
        smtp.login(account["username"], account["password"])
        smtp.send_message(msg)
        smtp.quit()
    except (guard.MailBlocked, MailError):
        raise
    except Exception as exc:
        print(f"[mail] smtp failed: {type(exc).__name__}")
        raise MailError(_safe_message(exc)) from exc
    sent = _sent_folder(account)
    if not sent:
        return
    conn = None
    try:
        conn = _open_imap(account)
        conn.append(_encoded(sent), "\\Seen", None, msg.as_bytes())
    except Exception:
        print("[mail] sent-append skipped")
    finally:
        if conn is not None:
            _close_imap(conn)


def test_account(account: dict) -> dict:
    imap_ok = False
    smtp_ok = False
    imap_error = ""
    smtp_error = ""
    try:
        conn = _open_imap(account)
        _close_imap(conn)
        imap_ok = True
    except (guard.MailBlocked, MailError) as exc:
        imap_error = str(exc)
    host = account["smtpHost"]
    port = int(account["smtpPort"])
    try:
        pin = guard.check_host(host, port)
        timeout = _timeout()
        security = account["smtpSecurity"]
        if security == "ssl":
            smtp: smtplib.SMTP = _PinnedSMTP_SSL(host, port, pin, timeout)
        else:
            smtp = _PinnedSMTP(host, port, pin, timeout)
            smtp.ehlo()
            if security == "starttls":
                smtp.starttls(context=_ssl_context())
                smtp.ehlo()
        smtp.login(account["username"], account["password"])
        smtp.quit()
        smtp_ok = True
    except Exception as exc:
        smtp_error = str(exc) if isinstance(exc, (guard.MailBlocked, MailError)) else _safe_message(exc)
    return {
        "imap": imap_ok,
        "smtp": smtp_ok,
        "imapError": imap_error,
        "smtpError": smtp_error,
    }

