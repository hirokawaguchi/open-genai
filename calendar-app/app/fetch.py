"""ICS URL の取得。接続先は guard で検査し、リダイレクトは追わない。"""

from __future__ import annotations

import os
from urllib.parse import urljoin

import httpx

from .guard import CalendarBlocked, check_ics_url

MAX_BYTES = int(os.environ.get("CALENDAR_ICS_MAX_BYTES", str(2 * 1024 * 1024)))
TIMEOUT = float(os.environ.get("CALENDAR_CONNECT_TIMEOUT", "30"))


class CalendarFetchError(Exception):
    pass


def fetch_ics(url: str) -> str:
    checked, _host, _port = check_ics_url(url)
    headers = {"User-Agent": "OpenGENAI-Calendar/0.1", "Accept": "text/calendar, text/plain, */*"}
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
            res = client.get(checked, headers=headers)
    except httpx.HTTPError as exc:
        raise CalendarFetchError("カレンダーを取得できませんでした") from exc
    if res.status_code in {301, 302, 303, 307, 308}:
        location = res.headers.get("location") or ""
        if not location:
            raise CalendarFetchError("カレンダーの転送先がありません")
        checked, _host, _port = check_ics_url(urljoin(checked, location))
        try:
            with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
                res = client.get(checked, headers=headers)
        except httpx.HTTPError as exc:
            raise CalendarFetchError("カレンダーを取得できませんでした") from exc
    if res.status_code >= 400:
        raise CalendarFetchError("カレンダーを取得できませんでした")
    data = res.content or b""
    if len(data) > MAX_BYTES:
        raise CalendarFetchError("カレンダーが大きすぎます")
    text = data.decode("utf-8", errors="replace")
    if "BEGIN:VCALENDAR" not in text:
        raise CalendarFetchError("ICS 形式ではありません")
    return text
