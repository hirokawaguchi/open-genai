"""メール文面の復号、表示用 HTML、モデルへ渡す前の伏せ字。"""

from __future__ import annotations

import base64
import re
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime

_LONG_NUMBER = re.compile(r"\d{12,}")
_SCRIPT = re.compile(r"(?is)<script\b[^>]*>.*?</script>")
_ACTIVE_TAG = re.compile(r"(?is)</?(?:iframe|object|embed|link|meta|base|form)\b[^>]*>")
_ON_ATTR = re.compile(r"(?i)\s+on[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)")
_JS_URL = re.compile(r"(?i)javascript\s*:")
_DOC = re.compile(r"(?is)<!DOCTYPE[^>]*>|</?(?:html|head|body)\b[^>]*>")
_IMG = re.compile(r"(?is)<img\b([^>]*)>")
_SRC = re.compile(r"(?i)\bsrc\s*=\s*([\"'])(.*?)\1")
_CSS_URL = re.compile(r"(?i)url\(\s*(['\"]?)https?:[^)]+\)")
_QUOTED = re.compile(rb'^"(.*)"$')

_NAME_SPECIAL = {
    "inbox": "inbox",
    "sent": "sent",
    "sent messages": "sent",
    "sent items": "sent",
    "[gmail]/sent mail": "sent",
    "drafts": "drafts",
    "[gmail]/drafts": "drafts",
    "trash": "trash",
    "bin": "trash",
    "deleted": "trash",
    "deleted messages": "trash",
    "deleted items": "trash",
    "[gmail]/trash": "trash",
    "junk": "junk",
    "spam": "junk",
    "junk mail": "junk",
    "[gmail]/spam": "junk",
    "archive": "archive",
    "[gmail]/all mail": "all",
}
_SPECIAL_LABEL = {
    "inbox": "受信トレイ",
    "sent": "送信済み",
    "drafts": "下書き",
    "trash": "ゴミ箱",
    "junk": "迷惑メール",
    "archive": "アーカイブ",
    "all": "すべてのメール",
}
_FLAG_SPECIAL = {
    "\\Inbox": "inbox",
    "\\Sent": "sent",
    "\\Drafts": "drafts",
    "\\Trash": "trash",
    "\\Junk": "junk",
    "\\Archive": "archive",
    "\\All": "all",
}
_CSP = (
    "<meta http-equiv=\"Content-Security-Policy\" "
    "content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline';\">"
)


def mask_long_numbers(text: str) -> str:
    """マイナンバーらしい連続数字を、モデルへ渡す前に伏せる。"""
    return _LONG_NUMBER.sub("［番号］", text or "")


def decode_mime(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (ValueError, UnicodeError, LookupError):
        return value


def date_iso(value: str | None) -> str:
    if not value:
        return ""
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        return value
    return parsed.isoformat()


def imap_utf7_encode(text: str) -> str:
    out: list[str] = []
    buf = bytearray()

    def flush() -> None:
        if not buf:
            return
        token = base64.b64encode(bytes(buf)).decode("ascii").rstrip("=").replace("/", ",")
        out.append("&" + token + "-")
        buf.clear()

    for ch in text or "":
        code = ord(ch)
        if ch == "&":
            flush()
            out.append("&-")
        elif 0x20 <= code <= 0x7E:
            flush()
            out.append(ch)
        else:
            buf.extend(ch.encode("utf-16-be"))
    flush()
    return "".join(out)


def imap_utf7_decode(text: str) -> str:
    out: list[str] = []
    index = 0
    raw = text or ""
    while index < len(raw):
        if raw[index] != "&":
            out.append(raw[index])
            index += 1
            continue
        end = raw.find("-", index)
        if end < 0:
            out.append(raw[index:])
            break
        token = raw[index + 1 : end]
        if token == "":
            out.append("&")
        else:
            b64 = token.replace(",", "/")
            pad = "=" * ((4 - len(b64) % 4) % 4)
            try:
                out.append(base64.b64decode(b64 + pad).decode("utf-16-be"))
            except (ValueError, UnicodeError):
                out.append(raw[index : end + 1])
        index = end + 1
    return "".join(out)


def decode_mailbox(raw: bytes) -> str:
    quoted = _QUOTED.match(raw.strip())
    if quoted:
        text = quoted.group(1).replace(b'\\"', b'"').replace(b"\\\\", b"\\")
    else:
        text = raw.strip()
    return imap_utf7_decode(text.decode("ascii", "replace"))


def special_of(flags: str, name: str) -> str:
    for flag, special in _FLAG_SPECIAL.items():
        if flag.lower() in flags.lower():
            return special
    return _NAME_SPECIAL.get(name.strip().lower(), "")


def folder_label(name: str, special: str) -> str:
    if special in _SPECIAL_LABEL:
        return _SPECIAL_LABEL[special]
    return name


def present_html(html: str) -> str:
    """表示用 HTML。外部画像、外部スタイル、スクリプトを除く。"""
    text = _SCRIPT.sub("", html or "")
    text = _ACTIVE_TAG.sub("", text)
    text = _ON_ATTR.sub("", text)
    text = _JS_URL.sub("", text)
    text = _CSS_URL.sub("none", text)
    text = _IMG.sub(_replace_image, text)
    text = _DOC.sub("", text).strip()
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
        f"{_CSP}</head><body>{text}</body></html>"
    )


def _replace_image(match: re.Match[str]) -> str:
    found = _SRC.search(match.group(1) or "")
    if found and found.group(2).lower().startswith("data:image/"):
        return match.group(0)
    return "［画像］"


def _payload_text(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        raw = part.get_payload()
        return raw if isinstance(raw, str) else ""
    if not isinstance(payload, bytes):
        return str(payload)
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def parse_message(raw: bytes) -> dict:
    """本文、表示用 HTML、添付の一覧を取り出す。"""
    from email import message_from_bytes

    msg = message_from_bytes(raw)
    texts: list[str] = []
    htmls: list[str] = []
    attachments: list[dict] = []
    index = 0

    def consider(part: Message) -> None:
        nonlocal index
        ctype = (part.get_content_type() or "").lower()
        disposition = (part.get("Content-Disposition") or "").lower()
        filename = decode_mime(part.get_filename())
        attached = "attachment" in disposition or bool(filename and ctype not in {"text/plain", "text/html"})
        if attached:
            payload = part.get_payload(decode=True)
            size = len(payload) if isinstance(payload, bytes) else 0
            attachments.append(
                {
                    "index": index,
                    "filename": filename or "attachment",
                    "contentType": ctype or "application/octet-stream",
                    "size": size,
                }
            )
            index += 1
            return
        if ctype == "text/plain":
            texts.append(_payload_text(part))
        elif ctype == "text/html":
            htmls.append(_payload_text(part))

    for part in _leaf_parts(msg):
        consider(part)

    text = "\n".join(piece.strip() for piece in texts if piece and piece.strip()).strip()
    html_source = "\n".join(piece for piece in htmls if piece and piece.strip()).strip()
    return {
        "subject": decode_mime(msg.get("Subject")),
        "from": decode_mime(msg.get("From")),
        "to": decode_mime(msg.get("To")),
        "cc": decode_mime(msg.get("Cc")),
        "date": date_iso(msg.get("Date")),
        "messageId": (msg.get("Message-ID") or "").strip(),
        "references": (msg.get("References") or "").strip(),
        "text": text,
        "html": present_html(html_source) if html_source else "",
        "attachments": attachments,
    }


def _leaf_parts(msg: Message) -> list[Message]:
    if not msg.is_multipart():
        return [msg]
    leaves: list[Message] = []
    for part in msg.walk():
        if part is msg or part.is_multipart():
            continue
        leaves.append(part)
    return leaves


def attachment_bytes(raw: bytes, index: int) -> tuple[str, str, bytes] | None:
    from email import message_from_bytes

    found = 0
    for part in _leaf_parts(message_from_bytes(raw)):
        ctype = (part.get_content_type() or "").lower()
        disposition = (part.get("Content-Disposition") or "").lower()
        filename = decode_mime(part.get_filename())
        attached = "attachment" in disposition or bool(
            filename and ctype not in {"text/plain", "text/html"}
        )
        if not attached:
            continue
        if found == index:
            payload = part.get_payload(decode=True)
            data = payload if isinstance(payload, bytes) else b""
            return filename or "attachment", ctype or "application/octet-stream", data
        found += 1
    return None
