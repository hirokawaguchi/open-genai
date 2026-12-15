"""メール送信の添付。アップロード済みファイルを、添付か本文のリンクにする。"""

from __future__ import annotations

import base64
import mimetypes
import os
from collections.abc import Callable
from typing import Any

MAX_FILES = 5
MAX_EACH = 15 * 1024 * 1024
MAX_TOTAL = 20 * 1024 * 1024
_LINK_TTL_DEFAULT = 7 * 24 * 3600
_LINK_TTL_MAX = 7 * 24 * 3600


def link_ttl() -> int:
    raw = (os.environ.get("MAIL_LINK_TTL") or "").strip()
    try:
        value = int(raw) if raw else _LINK_TTL_DEFAULT
    except ValueError:
        value = _LINK_TTL_DEFAULT
    return max(60, min(value, _LINK_TTL_MAX))


def normalize_mode(value: object) -> str:
    return "link" if str(value or "").strip() == "link" else "file"


ShareUrl = Callable[[str, bytes], str]


def _filename(key: str) -> str:
    name = key.split("/")[-1].replace("\r", "").replace("\n", "").strip()
    return name[:200] or "attachment"


def _load(files_dir: str, key: str) -> tuple[str, bytes]:
    cleaned = (key or "").strip().lstrip("/")
    parts = cleaned.split("/")
    if (
        len(parts) != 2
        or cleaned != os.path.normpath(cleaned)
        or any(part in {"", ".", ".."} for part in parts)
        or "\\" in cleaned
    ):
        raise ValueError("添付ファイルが不正です")
    root = os.path.abspath(files_dir)
    full = os.path.normpath(os.path.join(root, cleaned))
    if not full.startswith(root + os.sep):
        raise ValueError("添付ファイルが不正です")
    if not os.path.isfile(full):
        raise ValueError("添付ファイルが見つかりません")
    size = os.path.getsize(full)
    if size <= 0:
        raise ValueError("空のファイルは送れません")
    if size > MAX_EACH:
        raise ValueError("添付ファイルが大きすぎます")
    with open(full, "rb") as handle:
        data = handle.read()
    if len(data) > MAX_EACH:
        raise ValueError("添付ファイルが大きすぎます")
    return _filename(cleaned), data


def _keys(raw: object) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("添付ファイルが不正です")
    if len(raw) > MAX_FILES:
        raise ValueError(f"添付ファイルは{MAX_FILES}件までです")
    found: list[str] = []
    for item in raw:
        if isinstance(item, str):
            key = item.strip()
        elif isinstance(item, dict):
            key = str(item.get("key") or "").strip()
        else:
            raise ValueError("添付ファイルが不正です")
        if key and key not in found:
            found.append(key)
    return found


def append_links(body: str, items: list[tuple[str, str]]) -> str:
    lines = [
        "添付ファイル:",
        "次の署名付きURLを開くと、ファイルを表示できます。期限が切れると開けません。",
    ]
    for name, url in items:
        lines.append(f"- {name}")
        lines.append(url)
    block = "\n".join(lines)
    text = (body or "").rstrip()
    if not text:
        return block
    return f"{text}\n\n{block}"


def prepare_send(
    data: dict[str, Any],
    *,
    mode: str,
    files_dir: str,
    share: ShareUrl | None = None,
) -> dict[str, Any]:
    """クライアントのキーを、SMTP 添付か署名付きURLへ置き換える。"""
    keys = _keys(data.get("attachments"))
    payload = dict(data)
    if not keys:
        payload.pop("attachments", None)
        return payload
    loaded = [(key, *_load(files_dir, key)) for key in keys]
    total = sum(len(blob) for _key, _name, blob in loaded)
    if total > MAX_TOTAL:
        raise ValueError("添付ファイルが大きすぎます")
    chosen = normalize_mode(mode)
    if chosen == "link":
        if share is None:
            raise ValueError("ダウンロード用の署名付きURLを作れませんでした")
        items: list[tuple[str, str]] = []
        for _key, name, blob in loaded:
            url = share(name, blob)
            if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                raise ValueError("ダウンロード用の署名付きURLを作れませんでした")
            items.append((name, url))
        payload["body"] = append_links(str(payload.get("body") or ""), items)
        payload.pop("attachments", None)
        return payload
    files = []
    for _key, name, blob in loaded:
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        files.append(
            {
                "filename": name,
                "contentType": ctype,
                "data": base64.b64encode(blob).decode("ascii"),
            }
        )
    payload["attachments"] = files
    return payload
