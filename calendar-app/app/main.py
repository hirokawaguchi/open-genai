"""カレンダー（Open GENAI 専用ページ /calendar）。

Compose では profiles: ["calendar"] でオプション起動する。
庁内は backend が JWT 検証後、HMAC 署名付きでプロキシする。
連携 URL とフィードトークンは応答の一覧に出さない。
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, Response

from . import assist, guard, intauth
from .fetch import CalendarFetchError, fetch_ics
from .guard import CalendarBlocked
from .ics import emit_ics, public_event
from .store import CryptoError, get_store

API_KEY = os.environ.get("RAG_API_KEY", "local-rag-key")
TOKYO = ZoneInfo("Asia/Tokyo")
REFRESH_SECONDS = max(60, int(os.environ.get("CALENDAR_REFRESH_SECONDS", "900")))

app = FastAPI(title="Open GENAI Calendar", version="0.1.0")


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
    if isinstance(exc, (CalendarBlocked, CalendarFetchError, CryptoError, ValueError)):
        return JSONResponse(status_code=400, content={"error": str(exc)})
    print(f"[calendar] unexpected: {type(exc).__name__}")
    return JSONResponse(status_code=502, content={"error": "カレンダーの処理に失敗しました"})


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise ValueError("入力が不正です") from exc
    if not isinstance(body, dict):
        raise ValueError("入力が不正です")
    return body


def _window(from_text: str | None, to_text: str | None) -> tuple[datetime, datetime]:
    now = datetime.now(TOKYO)
    start = datetime.fromisoformat(from_text) if from_text else now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = datetime.fromisoformat(to_text) if to_text else start + timedelta(days=42)
    if start.tzinfo is None:
        start = start.replace(tzinfo=TOKYO)
    if end.tzinfo is None:
        end = end.replace(tzinfo=TOKYO)
    return start, end


def _overlaps(item: dict[str, Any], start: datetime, end: datetime) -> bool:
    try:
        item_start = datetime.fromisoformat(str(item.get("start") or ""))
        item_end = datetime.fromisoformat(str(item.get("end") or item.get("start") or ""))
    except ValueError:
        return False
    if item_start.tzinfo is None:
        item_start = item_start.replace(tzinfo=TOKYO)
    if item_end.tzinfo is None:
        item_end = item_end.replace(tzinfo=TOKYO)
    return item_end > start and item_start < end


def _refresh_url_source(tenant_id: str, user_id: str, source_id: str, url: str) -> None:
    store = get_store()
    try:
        text = fetch_ics(url)
        store.save_fetch(tenant_id, user_id, source_id, ics_text=text)
    except (CalendarBlocked, CalendarFetchError, CryptoError) as exc:
        secret = store.source_secret(tenant_id, user_id, source_id) or {}
        store.save_fetch(tenant_id, user_id, source_id, ics_text=secret.get("ics") or "", error=str(exc))


def _refresh_all_sources() -> None:
    store = get_store()
    for item in store.url_sources():
        _refresh_url_source(item["tenantId"], item["userId"], item["id"], item["url"])


async def _refresh_loop() -> None:
    while True:
        await asyncio.sleep(REFRESH_SECONDS)
        try:
            await asyncio.to_thread(_refresh_all_sources)
        except Exception as exc:  # noqa: BLE001
            print(f"[calendar] refresh failed: {type(exc).__name__}")


@app.on_event("startup")
async def _start_refresh() -> None:
    asyncio.create_task(_refresh_loop())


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
        }
    )


@app.get("/sources")
def list_sources(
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
    store = get_store()
    return JSONResponse(content={"sources": store.list_sources(tenant_id, user_id), "hidden": store.hidden_ids(tenant_id, user_id)})


@app.post("/sources")
async def add_source(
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
        label = str(body.get("label") or "").strip() or "カレンダー"
        url = str(body.get("url") or "").strip()
        ics_text = str(body.get("ics") or "")
        store = get_store()
        if ics_text:
            if "BEGIN:VCALENDAR" not in ics_text:
                raise ValueError("ICS 形式ではありません")
            source = store.add_source(tenant_id, user_id, label=label, url="", kind="file", ics_text=ics_text)
        else:
            guard.check_ics_url(url)
            source = store.add_source(tenant_id, user_id, label=label, url=url, kind="url")
            try:
                text = fetch_ics(url)
                store.save_fetch(tenant_id, user_id, source["id"], ics_text=text)
            except (CalendarBlocked, CalendarFetchError) as exc:
                store.save_fetch(tenant_id, user_id, source["id"], error=str(exc))
            source = store.get_source(tenant_id, user_id, source["id"]) or source
    except (CalendarBlocked, CalendarFetchError, CryptoError, ValueError) as exc:
        return _error(exc)
    return JSONResponse(status_code=201, content={"source": source})


@app.post("/sources/{source_id}/refresh")
def refresh_source(
    source_id: str,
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
    store = get_store()
    secret = store.source_secret(tenant_id, user_id, source_id)
    if not secret:
        return JSONResponse(status_code=404, content={"error": "カレンダーが見つかりません"})
    if secret["kind"] != "url":
        return JSONResponse(content={"source": store.get_source(tenant_id, user_id, source_id)})
    try:
        text = fetch_ics(secret["url"])
        store.save_fetch(tenant_id, user_id, source_id, ics_text=text)
    except (CalendarBlocked, CalendarFetchError, CryptoError) as exc:
        store.save_fetch(tenant_id, user_id, source_id, ics_text=secret.get("ics") or "", error=str(exc))
        return _error(exc)
    return JSONResponse(content={"source": store.get_source(tenant_id, user_id, source_id)})


@app.delete("/sources/{source_id}")
def delete_source(
    source_id: str,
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
    if not get_store().delete_source(tenant_id, user_id, source_id):
        return JSONResponse(status_code=404, content={"error": "カレンダーが見つかりません"})
    return JSONResponse(content={"ok": True})


@app.post("/hidden")
async def set_hidden(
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
        calendar_id = str(body.get("calendarId") or "").strip()
        if not calendar_id:
            raise ValueError("カレンダーを指定してください")
        get_store().set_hidden(tenant_id, user_id, calendar_id, bool(body.get("hidden")))
    except ValueError as exc:
        return _error(exc)
    return JSONResponse(content={"hidden": get_store().hidden_ids(tenant_id, user_id)})


@app.get("/events")
def list_events(
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = None,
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
    start, end = _window(from_, to)
    store = get_store()
    local = []
    for item in store.list_local(tenant_id, user_id):
        if _overlaps(item, start, end):
            local.append(public_event({**item, "start": datetime.fromisoformat(item["start"]), "end": datetime.fromisoformat(item["end"])}))
    imported = store.imported_events(tenant_id, user_id, start, end)
    return JSONResponse(
        content={
            "events": local + imported,
            "sources": store.list_sources(tenant_id, user_id),
            "hidden": store.hidden_ids(tenant_id, user_id),
        }
    )


@app.post("/events")
async def create_event(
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
        event = get_store().create_event(tenant_id, user_id, await _json(request))
    except ValueError as exc:
        return _error(exc)
    return JSONResponse(status_code=201, content={"event": event})


@app.patch("/events/{event_id}")
async def update_event(
    event_id: str,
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
        event = get_store().update_event(tenant_id, user_id, event_id, await _json(request))
    except ValueError as exc:
        return _error(exc)
    if not event:
        return JSONResponse(status_code=404, content={"error": "予定が見つかりません"})
    return JSONResponse(content={"event": event})


@app.delete("/events/{event_id}")
def delete_event(
    event_id: str,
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
    if not get_store().delete_event(tenant_id, user_id, event_id):
        return JSONResponse(status_code=404, content={"error": "予定が見つかりません"})
    return JSONResponse(content={"ok": True})


@app.get("/feed")
def get_feed(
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
    token = get_store().ensure_feed(tenant_id, user_id)
    return JSONResponse(content={"token": token})


@app.post("/feed/rotate")
def rotate_feed(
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
    token = get_store().rotate_feed(tenant_id, user_id)
    return JSONResponse(content={"token": token})


@app.put("/feed/context")
async def put_feed_context(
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
        identity = body.get("identity") if isinstance(body.get("identity"), dict) else {}
        overlay = body.get("overlay") if isinstance(body.get("overlay"), list) else []
        get_store().save_feed_context(tenant_id, user_id, identity=identity, overlay=overlay)
    except (CryptoError, ValueError) as exc:
        return _error(exc)
    return JSONResponse(content={"ok": True})


@app.get("/internal/feeds/{token}")
def internal_feed(
    token: str,
    x_api_key: str | None = Header(default=None),
) -> JSONResponse:
    err = _check_key(x_api_key)
    if err:
        return err
    owner = get_store().feed_owner(token)
    if not owner:
        return JSONResponse(status_code=404, content={"error": "フィードが見つかりません"})
    return JSONResponse(content=owner)


@app.put("/internal/feeds/{token}/overlay")
async def internal_feed_overlay(
    token: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
) -> JSONResponse:
    err = _check_key(x_api_key)
    if err:
        return err
    try:
        body = await _json(request)
        overlay = body.get("overlay") if isinstance(body.get("overlay"), list) else []
        if not get_store().save_feed_overlay(token, overlay):
            return JSONResponse(status_code=404, content={"error": "フィードが見つかりません"})
    except ValueError as exc:
        return _error(exc)
    return JSONResponse(content={"ok": True})


@app.get("/internal/feeds/{token}/ics")
def internal_feed_ics(
    token: str,
    x_api_key: str | None = Header(default=None),
) -> Response:
    err = _check_key(x_api_key)
    if err:
        return err
    body = get_store().feed_ics(token)
    if body is None:
        return JSONResponse(status_code=404, content={"error": "フィードが見つかりません"})
    return Response(content=body, media_type="text/calendar; charset=utf-8")


@app.get("/export.ics")
def export_ics(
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
    events = get_store().feed_events(tenant_id, user_id)
    body = emit_ics(events)
    return Response(content=body, media_type="text/calendar; charset=utf-8")


@app.post("/chat")
async def chat(
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err, _tenant_id, _user_id = _auth(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        body = await _json(request)
        history = body.get("messages") if isinstance(body.get("messages"), list) else []
        agenda = str(body.get("agenda") or "")
        messages = assist.build_messages(agenda=agenda, history=history)
        if not any(item["role"] == "user" and item["content"] != messages[1]["content"] for item in messages):
            raise ValueError("依頼を入力してください")
        text = await assist.complete(messages)
    except ValueError as exc:
        return _error(exc)
    except RuntimeError as exc:
        return JSONResponse(status_code=503, content={"error": str(exc)})
    except Exception as exc:
        print(f"[calendar] chat failed: {type(exc).__name__}")
        return JSONResponse(status_code=503, content={"error": "モデルに接続できませんでした"})
    return JSONResponse(content={"text": text})
