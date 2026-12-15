"""メールアプリの接続先、保存、本文、チャット文脈。ネットワークへは出さない。"""

from __future__ import annotations

import base64
import json
import sqlite3
from email.message import EmailMessage

import pytest
from conftest import load_service_module


def test_blocks_loopback_link_local_and_metadata() -> None:
    guard = load_service_module("mail-app/app/guard.py")
    for host in ("127.0.0.1", "169.254.169.254", "0.0.0.0", "::1", "localhost"):
        with pytest.raises(guard.MailBlocked):
            guard.check_host(host, 993)


def test_private_addresses_follow_the_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    guard = load_service_module("mail-app/app/guard.py")
    monkeypatch.delenv("MAIL_ALLOW_PRIVATE", raising=False)
    with pytest.raises(guard.MailBlocked):
        guard.check_host("10.1.2.3", 993)
    monkeypatch.setenv("MAIL_ALLOW_PRIVATE", "1")
    assert guard.check_host("10.1.2.3", 993) == "10.1.2.3"


def test_public_host_uses_the_resolved_address(monkeypatch: pytest.MonkeyPatch) -> None:
    guard = load_service_module("mail-app/app/guard.py")

    def fake_getaddrinfo(*_args, **_kwargs):
        return [(None, None, None, None, ("1.1.1.1", 993))]

    monkeypatch.setattr(guard.socket, "getaddrinfo", fake_getaddrinfo)
    assert guard.check_host("imap.example.jp", 993) == "1.1.1.1"


def test_private_resolution_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    guard = load_service_module("mail-app/app/guard.py")
    monkeypatch.delenv("MAIL_ALLOW_PRIVATE", raising=False)

    def fake_getaddrinfo(*_args, **_kwargs):
        return [(None, None, None, None, ("192.168.1.1", 993))]

    monkeypatch.setattr(guard.socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(guard.MailBlocked):
        guard.check_host("mail.example.jp", 993)


def test_password_stays_encrypted_and_scoped(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_SECRET", "test-mail-secret")
    crypto = load_service_module("mail-app/app/crypto.py")
    store_mod = load_service_module("mail-app/app/store.py")
    db = store_mod.Store(str(tmp_path / "mail.db"), crypto.load_fernet(str(tmp_path / "mail.key")))
    fields = {
        "label": "仕事",
        "email": "a@example.jp",
        "username": "a@example.jp",
        "imap_host": "imap.example.jp",
        "imap_port": 993,
        "imap_security": "ssl",
        "smtp_host": "smtp.example.jp",
        "smtp_port": 587,
        "smtp_security": "starttls",
    }
    public = db.create("tenant-a", "user-1", fields, "s3cret-mail")
    visible = json.dumps(public, ensure_ascii=False)
    assert "password" not in public
    assert public["attachmentMode"] == "file"
    assert "s3cret-mail" not in visible
    saved = db.get("tenant-a", "user-1", public["id"])
    assert saved["password"] == "s3cret-mail"
    assert db.list_accounts("tenant-b", "user-1") == []
    assert db.get("tenant-b", "user-1", public["id"]) is None


def test_message_text_attachment_and_remote_images() -> None:
    textutil = load_service_module("mail-app/app/textutil.py")
    msg = EmailMessage()
    msg["Subject"] = "件名"
    msg["From"] = "送信者 <from@example.jp>"
    msg.set_content("本文です")
    msg.add_attachment(b"hello", maintype="application", subtype="octet-stream", filename="memo.txt")
    parsed = textutil.parse_message(msg.as_bytes())
    assert parsed["subject"] == "件名"
    assert "本文です" in parsed["text"]
    assert parsed["attachments"][0]["filename"] == "memo.txt"
    filename, _ctype, data = textutil.attachment_bytes(msg.as_bytes(), 0)
    assert filename == "memo.txt"
    assert data == b"hello"
    html = textutil.present_html(
        '<img src="https://evil.test/a.png"><img src="data:image/png;base64,aaa">'
        '<a href="javascript:alert(1)">x</a>'
    )
    assert "https://evil.test" not in html
    assert "javascript:" not in html
    assert "data:image/png;base64,aaa" in html
    assert textutil.imap_utf7_decode(textutil.imap_utf7_encode("受信トレイ")) == "受信トレイ"


def test_chat_prompt_masks_numbers_and_omits_unrelated_secret() -> None:
    assist = load_service_module("mail-app/app/assist.py")
    secret = "s3cret-mail"
    messages = assist.build_messages(
        mail_text="番号は 123456789012 です",
        history=[{"role": "user", "content": "要約する"}],
        draft=None,
    )
    blob = json.dumps(messages, ensure_ascii=False)
    assert secret not in blob
    assert "123456789012" not in blob
    assert "［番号］" in blob
    assert "要約する" in blob
    assert "送信、削除、移動はできません" in messages[0]["content"]
    assert "利用者の依頼に書かれた内容は使ってください" in messages[0]["content"]


def test_attachment_mode_survives_old_database(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_SECRET", "test-mail-secret")
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE accounts (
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
            password_enc TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()
    crypto = load_service_module("mail-app/app/crypto.py")
    store_mod = load_service_module("mail-app/app/store.py")
    db = store_mod.Store(str(path), crypto.load_fernet(str(tmp_path / "mail.key")))
    fields = {
        "label": "仕事",
        "email": "a@example.jp",
        "username": "a@example.jp",
        "imap_host": "imap.example.jp",
        "imap_port": 993,
        "imap_security": "ssl",
        "smtp_host": "smtp.example.jp",
        "smtp_port": 587,
        "smtp_security": "starttls",
    }
    created = db.create("tenant-a", "user-1", fields, "s3cret-mail")
    assert created["attachmentMode"] == "file"
    saved = db.update("tenant-a", "user-1", created["id"], {**fields, "attachment_mode": "link"}, None)
    assert saved["attachmentMode"] == "link"
    kept = db.update("tenant-a", "user-1", created["id"], fields, None)
    assert kept["attachmentMode"] == "link"


def test_outgoing_attachment_roundtrip() -> None:
    mailio = load_service_module("mail-app/app/mailio.py")
    textutil = load_service_module("mail-app/app/textutil.py")
    msg = EmailMessage()
    msg.set_content("本文")
    mailio.add_attachments(
        msg,
        [
            {
                "filename": "memo.txt",
                "contentType": "text/plain",
                "data": base64.b64encode(b"hello").decode("ascii"),
            }
        ],
    )
    parsed = textutil.parse_message(msg.as_bytes())
    assert parsed["attachments"][0]["filename"] == "memo.txt"
    _name, _ctype, data = textutil.attachment_bytes(msg.as_bytes(), 0)
    assert data == b"hello"


def test_send_uses_saved_file_or_link(tmp_path) -> None:
    attach = load_service_module("backend/app/mail_attach.py")
    folder = tmp_path / "files" / "11111111-1111-1111-1111-111111111111"
    folder.mkdir(parents=True)
    (folder / "memo.txt").write_bytes(b"hello")
    key = "11111111-1111-1111-1111-111111111111/memo.txt"
    payload = {"to": "b@example.jp", "subject": "件名", "body": "本文", "attachments": [{"key": key}]}
    seen: list[bytes] = []

    def share(name: str, blob: bytes) -> str:
        seen.append(blob)
        return f"https://example.jp/open-genai/{name}?X-Amz-Signature=abc"

    linked = attach.prepare_send(
        payload,
        mode="link",
        files_dir=str(tmp_path / "files"),
        share=share,
    )
    assert "attachments" not in linked
    assert seen == [b"hello"]
    assert "https://example.jp/open-genai/memo.txt?X-Amz-Signature=abc" in linked["body"]
    assert "/api/files/" not in linked["body"]
    with pytest.raises(ValueError):
        attach.prepare_send(payload, mode="link", files_dir=str(tmp_path / "files"))
    filed = attach.prepare_send(
        payload,
        mode="file",
        files_dir=str(tmp_path / "files"),
    )
    assert filed["body"] == "本文"
    assert base64.b64decode(filed["attachments"][0]["data"]) == b"hello"
    assert "key" not in filed["attachments"][0]
    with pytest.raises(ValueError):
        attach.prepare_send(
            {**payload, "attachments": [{"key": "../secret.txt"}]},
            mode="file",
            files_dir=str(tmp_path / "files"),
        )


def test_missing_internal_signature_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INTERNAL_SIGNING_SECRET", "mail-test-secret")
    auth = load_service_module("mail-app/app/intauth.py")
    assert auth.verify("user", "", "tenant", None, None, "") is False
    ts, sig = auth.sign("user", "", "tenant", "")
    assert auth.verify("user", "", "tenant", ts, sig, "") is True
    assert auth.verify("user", "", "other-tenant", ts, sig, "") is False
