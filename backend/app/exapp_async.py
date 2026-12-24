"""AI アプリの非同期処理（202 Accepted とポーリング）。

AI アプリ API 仕様の「非同期処理の場合」に沿い、受け付けた処理の status_url へ
完了まで問い合わせる。履歴や監査ログは扱わず、呼び出し側（main.py）に任せる。
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

# 受付時と途中経過の既定文言。空だと画面に文字起こし用の文言が出る。
ACCEPTED_MESSAGE = "処理を受け付けました。完了までしばらくお待ちください。"
PROGRESS_MESSAGE = "処理を実行しています。完了までしばらくお待ちください。"

POLL_INTERVAL_SECONDS = 5.0
POLL_INTERVAL_MAX_SECONDS = 30.0
POLL_INTERVAL_FACTOR = 1.5
POLL_REQUEST_TIMEOUT = 60.0
# 受付からの期限。再起動しても延びない。
JOB_TIMEOUT_SECONDS = 24 * 3600.0
# 再試行で直る見込みが薄い応答（404 など）を、続けて何回まで待つか。
MAX_BAD_RESPONSES = 5

_MAX_STATUS_URL_LENGTH = 2048
_RETRYABLE_STATUS = frozenset({408, 425, 429})
_LOG_CHARS = 1000

# 拡張子から補う種類。python:3.12 の標準の表には docx / xlsx / pptx が無い。
# html / svg は、保存先のドメインでブラウザに解釈させないため載せない。
_MIME_BY_EXTENSION = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "doc": "application/msword",
    "xls": "application/vnd.ms-excel",
    "ppt": "application/vnd.ms-powerpoint",
    "csv": "text/csv",
    "txt": "text/plain",
    "md": "text/markdown",
    "json": "application/json",
    "zip": "application/zip",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "bmp": "image/bmp",
}
_DEFAULT_MIME = "application/octet-stream"


class StatusUrlError(ValueError):
    """status_url または endpoint が問い合わせ先として使えない。"""


@dataclass(frozen=True)
class PollResult:
    """問い合わせの結末。status は COMPLETED / ERROR / DELETED。"""

    status: str
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""


def _parse_endpoint(endpoint: str) -> httpx.URL:
    try:
        url = httpx.URL(endpoint)
    except (httpx.InvalidURL, TypeError) as e:
        raise StatusUrlError("endpoint の形式が不正です") from e
    if url.scheme not in ("http", "https") or not url.host:
        raise StatusUrlError("endpoint の形式が不正です")
    return url


def endpoint_origin(endpoint: str) -> str:
    """endpoint のオリジン（scheme://host[:port]）。既定ポートは省く。"""
    url = _parse_endpoint(endpoint)
    host = f"[{url.host}]" if ":" in url.host else url.host
    port = f":{url.port}" if url.port is not None else ""
    return f"{url.scheme}://{host}{port}"


def resolve_status_url(status_url: Any, endpoint: str) -> str:
    """status_url を endpoint と同じオリジンの URL に解決する。

    API キーを別の接続先へ送らないよう、/ で始まるパスだけを許す。
    """
    if not isinstance(status_url, str) or not status_url:
        raise StatusUrlError("status_url がありません")
    if len(status_url) > _MAX_STATUS_URL_LENGTH:
        raise StatusUrlError("status_url が長すぎます")
    if (
        not status_url.startswith("/")
        or status_url.startswith("//")
        or "\\" in status_url
        or "#" in status_url
        or status_url != status_url.strip()
        or any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in status_url)
    ):
        raise StatusUrlError("status_url には / で始まるパスを指定してください")
    base = _parse_endpoint(endpoint)
    try:
        resolved = base.join(status_url)
    except (httpx.InvalidURL, ValueError) as e:
        raise StatusUrlError("status_url の形式が不正です") from e
    if endpoint_origin(str(resolved)) != endpoint_origin(endpoint):
        raise StatusUrlError("status_url が endpoint と同じオリジンではありません")
    return str(resolved)


def safe_text(value: str) -> str:
    """JSON の単独サロゲートを、履歴に保存できる文字に置き換える。"""
    return value.encode("utf-8", errors="replace").decode("utf-8")


def accepted_message(data: dict[str, Any]) -> str:
    """受付時に画面へ出す文言。"""
    outputs = data.get("outputs")
    if isinstance(outputs, str) and outputs.strip():
        return safe_text(outputs)
    return ACCEPTED_MESSAGE


def normalize_artifacts(artifacts: Any) -> Any:
    """contents を content に読み替え、無い mime_type を拡張子から補う。

    mime_type の無い content は画像とみなされるため、非同期の結果では必ず補う。
    """
    if not isinstance(artifacts, list):
        return None
    out: list[Any] = []
    for item in artifacts:
        if not isinstance(item, dict):
            continue
        # 外部の object_key を履歴の削除処理に渡さない。
        art = {
            k: safe_text(item[k])
            for k in ("display_name", "mime_type", "file_url")
            if isinstance(item.get(k), str)
        }
        content = item.get("content") or item.get("contents")
        if isinstance(content, str) and content:
            art["content"] = safe_text(content)
            if not art.get("mime_type"):
                name = str(art.get("display_name") or "")
                ext = name.rpartition(".")[2].lower() if "." in name else ""
                art["mime_type"] = _MIME_BY_EXTENSION.get(ext, _DEFAULT_MIME)
        out.append(art)
    return out


def _clip(value: Any) -> str:
    return repr(value)[:_LOG_CHARS]


async def _request_status(
    url: str, headers: dict[str, str], label: str
) -> tuple[str, dict[str, Any]]:
    """1 回問い合わせ、(結果の種類, 応答) を返す。

    種類は ok / retry（一時的な失敗）/ bad（続くなら諦める）/ redirect。
    """
    try:
        async with httpx.AsyncClient(
            timeout=POLL_REQUEST_TIMEOUT, follow_redirects=False
        ) as client:
            res = await client.get(url, headers=headers)
    except httpx.HTTPError as e:
        print(f"[exapps-async] {label} 問い合わせの接続失敗: {e!r}")
        return "retry", {}
    if 300 <= res.status_code < 400:
        print(f"[exapps-async] {label} リダイレクトは追いません status={res.status_code}")
        return "redirect", {}
    if not res.is_success:
        print(
            f"[exapps-async] {label} 問い合わせ失敗 status={res.status_code} "
            f"body={_clip(res.text)}"
        )
        if res.status_code >= 500 or res.status_code in _RETRYABLE_STATUS:
            return "retry", {}
        return "bad", {}
    try:
        data = res.json()
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict) or data.get("status") not in (
        "PENDING",
        "IN_PROGRESS",
        "COMPLETED",
        "ERROR",
    ):
        print(f"[exapps-async] {label} 問い合わせの応答が不正です body={_clip(res.text)}")
        return "bad", {}
    return "ok", data


def check_origin(app_def: dict[str, Any] | None, origin: str) -> str:
    """受付時のオリジンと一致する現在の endpoint を返す。"""
    if app_def is None:
        raise StatusUrlError("AI アプリが削除されました")
    endpoint = str(app_def.get("endpoint") or "")
    if endpoint_origin(endpoint) != origin:
        raise StatusUrlError("受付後に endpoint の接続先が変わりました")
    return endpoint


async def poll_until_done(
    *,
    status_url: str,
    origin: str,
    user_id: str,
    accepted_at: float,
    load_app: Callable[[], dict[str, Any] | None],
    is_alive: Callable[[], bool],
    report: Callable[[str, str | None], bool],
    label: str = "",
) -> PollResult:
    """完了・エラー・期限切れ・履歴の削除のいずれかまで問い合わせる。

    load_app はいまのアプリ定義を返す。API キーは毎回ここから取り、接続先が
    受付時の origin と違えば送らない。is_alive と report は、履歴が削除されて
    いれば False を返す。report の progress が None なら、文言は変えない。
    """
    deadline = accepted_at + JOB_TIMEOUT_SECONDS
    interval = POLL_INTERVAL_SECONDS
    bad_responses = 0
    while True:
        await asyncio.sleep(max(0.0, min(interval, deadline - time.time())))
        interval = min(interval * POLL_INTERVAL_FACTOR, POLL_INTERVAL_MAX_SECONDS)

        try:
            if not is_alive():
                return PollResult("DELETED")
            app_def = load_app()
            endpoint = check_origin(app_def, origin)
            url = resolve_status_url(status_url, endpoint)
        except sqlite3.OperationalError as e:
            print(f"[exapps-async] {label} 履歴またはアプリの確認に失敗: {e}")
            if time.time() >= deadline:
                return PollResult("ERROR", error_code="WORKFLOW_ERROR")
            continue
        except StatusUrlError as e:
            print(f"[exapps-async] {label} 問い合わせを中止します: {e}")
            return PollResult("ERROR", error_code="WORKFLOW_ERROR")

        remaining = deadline - time.time()
        if remaining <= 0:
            print(f"[exapps-async] {label} 期限までに完了しませんでした")
            return PollResult("ERROR", error_code="WORKFLOW_ERROR")
        try:
            async with asyncio.timeout(min(POLL_REQUEST_TIMEOUT, remaining)):
                kind, data = await _request_status(
                    url,
                    {"x-api-key": str(app_def.get("apiKey") or ""), "x-user-id": user_id},
                    label,
                )
        except TimeoutError:
            print(f"[exapps-async] {label} 問い合わせがタイムアウトしました")
            kind, data = "retry", {}
        if time.time() >= deadline:
            print(f"[exapps-async] {label} 期限までに完了しませんでした")
            return PollResult("ERROR", error_code="WORKFLOW_ERROR")
        if kind == "redirect":
            return PollResult("ERROR", error_code="WORKFLOW_ERROR")
        if kind == "bad":
            bad_responses += 1
            if bad_responses >= MAX_BAD_RESPONSES:
                return PollResult("ERROR", error_code="WORKFLOW_ERROR")
        else:
            bad_responses = 0
        if kind == "ok":
            status = data["status"]
            if status == "COMPLETED":
                return PollResult("COMPLETED", data)
            if status == "ERROR":
                print(
                    f"[exapps-async] {label} AI アプリがエラーを返しました "
                    f"error={_clip(data.get('error'))}"
                )
                return PollResult("ERROR", data, str(data.get("error_code") or ""))
            progress = data.get("progress")
            if not isinstance(progress, str) or not progress.strip():
                # 待機中は受付時の文言を残す
                progress = None if status == "PENDING" else PROGRESS_MESSAGE
            if progress is not None:
                progress = safe_text(progress)
            try:
                if not report(
                    "ACCEPTED" if status == "PENDING" else "IN_PROGRESS", progress
                ):
                    return PollResult("DELETED")
            except sqlite3.OperationalError as e:
                print(f"[exapps-async] {label} 進捗の保存に失敗: {e}")
