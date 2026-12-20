"""貼り付けと、txt / Markdown / Word / 文字入り PDF から本文を取る。"""

from __future__ import annotations

import base64
from pathlib import Path

from shared.docextract import _extract_raw_text

from .errors import KouyoubunError

ALLOWED_EXTS = {".txt", ".md", ".docx", ".pdf"}


def extract_upload(name: str, raw: bytes, *, max_bytes: int, max_chars: int) -> str:
    filename = (name or "document").strip() or "document"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise KouyoubunError("扱えるファイルは txt、Markdown、Word（.docx）、文字入り PDF です。")
    if len(raw) > max_bytes:
        raise KouyoubunError(f"ファイルサイズが上限（{max_bytes} bytes）を超えています。")
    text, error = _extract_raw_text(filename, "", base64.b64encode(raw).decode("ascii"))
    if error:
        raise KouyoubunError(error.strip("()"))
    body = (text or "").strip()
    if not body:
        if ext == ".pdf":
            raise KouyoubunError("文字が取れない PDF は点検できません。")
        raise KouyoubunError(f"{filename} からテキストを抽出できませんでした。")
    if len(body) > max_chars:
        raise KouyoubunError(f"本文が上限（{max_chars} 字）を超えています。")
    return body


def normalize_paste(text: str, *, max_chars: int) -> str:
    body = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not body:
        raise KouyoubunError("点検する本文がありません。")
    if len(body) > max_chars:
        raise KouyoubunError(f"本文が上限（{max_chars} 字）を超えています。")
    return body
