"""メール（Open GENAI 専用ページ /mail）。

Compose では profiles: ["mail"] でオプション起動する。
庁内は backend が JWT 検証後、HMAC 署名付きでプロキシする。
パスワードは応答に出さない。本文は保存しない。
"""

from __future__ import annotations

import asyncio
import os
import re
from datetime import timedelta
from urllib.parse import quote

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response

from . import assist, guard, intauth, mailio
from .guard import MailBlocked
from .mailio import MailError
from .store import MAX_ACCOUNTS, CryptoError, get_store

API_KEY = os.environ.get("RAG_API_KEY", "local-rag-key")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_UID = re.compile(r"^\d{1,20}$")
_SECURITIES = {"ssl", "starttls", "plain"}
_SEND_LIMIT = int(os.environ.get("MAIL_SEND_PER_HOUR", "30"))

app = FastAPI(title="Open GENAI Mail", version="0.1.0")


def _check_key(x_api_key: str | None) -> JSONResponse | None:
    if API_KEY and x_api_key != API_KEY:
        return JSONResponse(status_code=401, content={"error": "invalid api key"})
    return None


def _auth(
    x_api_key: str | None,
    x_user_id: str | None,
    x_user_groups: str | None,
    x_scope: str | None,
    x_user_ts: str | None,
    x_user_sig: str | None,
    x_user_tags: str | None,
) -> tuple[JSONResponse | None, str, str]:
    err = _check_key(x_api_key)
    if err:
        return err, "", ""
    if not intauth.verify(x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags):
        return JSONResponse(status_code=401, content={"error": "invalid internal signature"}), "", ""
    if not x_user_id or not x_scope:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), "", ""
    return None, x_scope, x_user_id


def _error(exc: Exception) -> JSONResponse:
    if isinstance(exc, (MailBlocked, MailError, CryptoError, ValueError)):
        return JSONResponse(status_code=400, content={"error": str(exc)})
    print(f"[mail] unexpected: {type(exc).__name__}")
    return JSONResponse(status_code=502, content={"error": "メールの処理に失敗しました"})


def _text(value: object, limit: int) -> str:
    text = str(value or "").replace("\r", "").replace("\n", " ").strip()
    return text[:limit]


def _addresses(value: object) -> list[str]:
    if isinstance(value, str):
        parts = re.split(r"[,;\n]", value)
    elif isinstance(value, list):
        parts = [str(item) for item in value]
    else:
        parts = []
    found: list[str] = []
    for part in parts:
        email = part.strip()
        if not email:
            continue
        if not _EMAIL.match(email) or len(email) > 320:
            raise ValueError("宛先の形式が正しくありません")
        if email not in found:
            found.append(email)
    return found


def _fields(body: dict, *, creating: bool) -> tuple[dict, str | None]:
    if not isinstance(body, dict):
        raise ValueError("入力が不正です")
    email = _text(body.get("email"), 320)
    if not _EMAIL.match(email):
        raise ValueError("メールアドレスの形式が正しくありません")
    username = _text(body.get("username"), 320) or email
    label = _text(body.get("label"), 80) or email
    imap_security = str(body.get("imapSecurity") or "ssl")
    smtp_security = str(body.get("smtpSecurity") or "starttls")
    if imap_security not in _SECURITIES or smtp_security not in _SECURITIES:
        raise ValueError("暗号化方式が不正です")
    try:
        imap_port = int(body.get("imapPort"))
        smtp_port = int(body.get("smtpPort"))
    except (TypeError, ValueError) as exc:
        raise ValueError("ポートが不正です") from exc
    imap_host = _text(body.get("imapHost"), 253)
    smtp_host = _text(body.get("smtpHost"), 253)
    guard._normalize_host(imap_host)
    guard._normalize_host(smtp_host)
    if not 1 <= imap_port <= 65535 or not 1 <= smtp_port <= 65535:
        raise ValueError("ポートが不正です")
    password = body.get("password")
    if password is not None and not isinstance(password, str):
        raise ValueError("パスワードが不正です")
    if creating and not (password or "").strip():
        raise ValueError("パスワードを入力してください")
    if password is not None and len(password) > 1024:
        raise ValueError("パスワードが長すぎます")
    mode = body.get("attachmentMode")
    if mode is not None and str(mode) not in {"file", "link"}:
        raise ValueError("添付の送り方が不正です")
    fields = {
        "label": label,
        "email": email,
        "username": username,
        "imap_host": imap_host,
        "imap_port": imap_port,
        "imap_security": imap_security,
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "smtp_security": smtp_security,
        "attachment_mode": None if mode is None else str(mode),
    }
    return fields, (password or "").strip() or None


def _folder(value: object) -> str:
    folder = str(value or "INBOX").strip()
    if not folder or len(folder) > 200 or any(ch in folder for ch in "\r\n"):
        raise ValueError("フォルダ名が不正です")
    return folder


def _uid(uid: str) -> str:
    if not _UID.match(uid or ""):
        raise ValueError("メールの指定が不正です")
    return uid


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception as exc:
        raise ValueError("入力が不正です") from exc
    if not isinstance(body, dict):
        raise ValueError("入力が不正です")
    return body


async def _account(tenant_id: str, user_id: str, account_id: str) -> dict:
    try:
        account = await asyncio.to_thread(get_store().get, tenant_id, user_id, account_id)
    except CryptoError as exc:
        raise MailError(str(exc)) from exc
    if not account:
        raise MailError("アカウントが見つかりません")
    return account


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/config")
def get_config(
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, _, _ = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    return JSONResponse(
        content={
            "enabled": True,
            "model": assist.model_name(),
            "allowPrivate": guard.allow_private(),
            "maxAccounts": MAX_ACCOUNTS,
        }
    )


@app.get("/accounts")
def list_accounts(
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    return JSONResponse(content={"accounts": get_store().list_accounts(tenant_id, user_id)})


@app.post("/accounts")
async def create_account(
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        fields, password = _fields(await _json(request), creating=True)
        account = get_store().create(tenant_id, user_id, fields, password or "")
    except (MailBlocked, ValueError, CryptoError) as exc:
        return _error(exc)
    return JSONResponse(content={"account": account})


@app.patch("/accounts/{account_id}")
async def update_account(
    account_id: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        fields, password = _fields(await _json(request), creating=False)
        account = get_store().update(tenant_id, user_id, account_id, fields, password)
    except (MailBlocked, ValueError, CryptoError) as exc:
        return _error(exc)
    if not account:
        return JSONResponse(status_code=404, content={"error": "アカウントが見つかりません"})
    return JSONResponse(content={"account": account})


@app.delete("/accounts/{account_id}")
def delete_account(
    account_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    if not get_store().delete(tenant_id, user_id, account_id):
        return JSONResponse(status_code=404, content={"error": "アカウントが見つかりません"})
    return JSONResponse(content={"ok": True})


@app.post("/accounts/{account_id}/test")
async def test_account(
    account_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        account = await _account(tenant_id, user_id, account_id)
        result = await asyncio.to_thread(mailio.test_account, account)
    except (MailBlocked, MailError, ValueError) as exc:
        return _error(exc)
    return JSONResponse(content=result)


@app.get("/accounts/{account_id}/folders")
async def folders(
    account_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        account = await _account(tenant_id, user_id, account_id)
        rows = await asyncio.to_thread(mailio.list_folders, account)
    except (MailBlocked, MailError, ValueError) as exc:
        return _error(exc)
    return JSONResponse(content={"folders": rows})


@app.get("/accounts/{account_id}/messages")
async def messages(
    account_id: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        folder = _folder(request.query_params.get("folder"))
        query = str(request.query_params.get("q") or "")[:200]
        offset = max(0, int(request.query_params.get("offset") or 0))
        account = await _account(tenant_id, user_id, account_id)
        result = await asyncio.to_thread(mailio.list_messages, account, folder, query, offset)
    except (MailBlocked, MailError, ValueError) as exc:
        return _error(exc)
    return JSONResponse(content=result)


@app.get("/accounts/{account_id}/messages/{uid}")
async def message(
    account_id: str,
    uid: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        account = await _account(tenant_id, user_id, account_id)
        result = await asyncio.to_thread(
            mailio.get_message, account, _folder(request.query_params.get("folder")), _uid(uid)
        )
    except (MailBlocked, MailError, ValueError) as exc:
        return _error(exc)
    return JSONResponse(content={"message": result})


@app.get("/accounts/{account_id}/messages/{uid}/attachments/{index}")
async def attachment(
    account_id: str,
    uid: str,
    index: int,
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> Response:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    if index < 0:
        return JSONResponse(status_code=400, content={"error": "添付ファイルが見つかりません"})
    try:
        account = await _account(tenant_id, user_id, account_id)
        filename, ctype, data = await asyncio.to_thread(
            mailio.get_attachment,
            account,
            _folder(request.query_params.get("folder")),
            _uid(uid),
            index,
        )
    except (MailBlocked, MailError, ValueError) as exc:
        return _error(exc)
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return Response(
        content=data,
        media_type=ctype,
        headers={"Content-Disposition": disposition},
    )


@app.post("/accounts/{account_id}/messages/{uid}/flags")
async def flags(
    account_id: str,
    uid: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        body = await _json(request)
        seen = body.get("seen") if isinstance(body.get("seen"), bool) else None
        flagged = body.get("flagged") if isinstance(body.get("flagged"), bool) else None
        account = await _account(tenant_id, user_id, account_id)
        await asyncio.to_thread(
            mailio.set_flags,
            account,
            _folder(body.get("folder")),
            _uid(uid),
            seen,
            flagged,
        )
    except (MailBlocked, MailError, ValueError) as exc:
        return _error(exc)
    return JSONResponse(content={"ok": True})


@app.post("/accounts/{account_id}/messages/{uid}/move")
async def move(
    account_id: str,
    uid: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        body = await _json(request)
        account = await _account(tenant_id, user_id, account_id)
        await asyncio.to_thread(
            mailio.move_message,
            account,
            _folder(body.get("folder")),
            _uid(uid),
            _folder(body.get("dest")),
        )
    except (MailBlocked, MailError, ValueError) as exc:
        return _error(exc)
    return JSONResponse(content={"ok": True})


@app.delete("/accounts/{account_id}/messages/{uid}")
async def delete_message(
    account_id: str,
    uid: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        account = await _account(tenant_id, user_id, account_id)
        await asyncio.to_thread(
            mailio.delete_message,
            account,
            _folder(request.query_params.get("folder")),
            _uid(uid),
        )
    except (MailBlocked, MailError, ValueError) as exc:
        return _error(exc)
    return JSONResponse(content={"ok": True})


@app.post("/accounts/{account_id}/send")
async def send(
    account_id: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        body = await _json(request)
        to = _addresses(body.get("to"))
        cc = _addresses(body.get("cc"))
        bcc = _addresses(body.get("bcc"))
        if not to and not cc and not bcc:
            raise ValueError("宛先を入力してください")
        subject = str(body.get("subject") or "")
        text = str(body.get("body") or "")
        attachments = body.get("attachments") or []
        if attachments is not None and not isinstance(attachments, list):
            raise ValueError("添付ファイルが不正です")
        if len(subject) > 500 or len(text) > 200_000:
            raise ValueError("メールが長すぎます")
        if "\r" in subject or "\n" in subject:
            raise ValueError("件名が不正です")
        store = get_store()
        if store.send_count(tenant_id, user_id, timedelta(hours=1)) >= _SEND_LIMIT:
            return JSONResponse(
                status_code=429,
                content={"error": "送信の回数制限に達しました。しばらくしてから再度お試しください。"},
            )
        account = await _account(tenant_id, user_id, account_id)
        await asyncio.to_thread(
            mailio.send_message,
            account,
            {
                "to": to,
                "cc": cc,
                "bcc": bcc,
                "subject": subject,
                "body": text,
                "inReplyTo": _text(body.get("inReplyTo"), 998),
                "references": _text(body.get("references"), 2000),
                "attachments": attachments,
            },
        )
        store.record_send(tenant_id, user_id)
    except (MailBlocked, MailError, ValueError, CryptoError) as exc:
        return _error(exc)
    return JSONResponse(content={"ok": True})


@app.post("/accounts/{account_id}/chat")
async def chat(
    account_id: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, tenant_id, user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        body = await _json(request)
        history = body.get("messages") if isinstance(body.get("messages"), list) else []
        draft = body.get("draft") if isinstance(body.get("draft"), dict) else None
        folder = str(body.get("folder") or "").strip()
        uid = str(body.get("uid") or "").strip()
        mail_text = ""
        if folder and uid:
            account = await _account(tenant_id, user_id, account_id)
            message = await asyncio.to_thread(mailio.get_message, account, _folder(folder), _uid(uid))
            mail_text = (
                f"件名: {message.get('subject') or ''}\n"
                f"差出人: {message.get('from') or ''}\n"
                f"宛先: {message.get('to') or ''}\n"
                f"本文:\n{message.get('text') or ''}"
            )
        elif not draft:
            raise ValueError("メールを開くか、作成画面を開いてください")
        messages = assist.build_messages(mail_text=mail_text, history=history, draft=draft)
        if not any(item["role"] == "user" and item["content"] != messages[1]["content"] for item in messages):
            raise ValueError("依頼を入力してください")
        text = await assist.complete(messages)
    except (MailBlocked, MailError, ValueError, CryptoError) as exc:
        return _error(exc)
    except RuntimeError as exc:
        return JSONResponse(status_code=503, content={"error": str(exc)})
    except Exception as exc:
        print(f"[mail] chat failed: {type(exc).__name__}")
        return JSONResponse(status_code=503, content={"error": "モデルに接続できませんでした"})
    return JSONResponse(content={"text": text, "model": assist.model_name()})
