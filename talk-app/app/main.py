"""トーク（Open GENAI 専用ページ /talk）。

Compose では profiles: ["talk"] でオプション起動する。
庁内は backend が JWT 検証後、HMAC 署名付きでプロキシする。
部屋は棟に属し、チーム ID は持たない。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from . import bridge, intauth
from .preview import office_preview
from .stamps import STAMPS
from .store import TalkError, get_store

API_KEY = os.environ.get("RAG_API_KEY", "local-rag-key")


def _accept_bridge(incoming: dict[str, str]) -> None:
    get_store().accept_bridge(
        gateway=incoming["gateway"],
        username=incoming["username"],
        remote_id=incoming["remote_id"],
        text=incoming["text"],
    )


def _relay(room_id: str, message: dict) -> None:
    text = bridge.outbound_text(message)
    gateway = get_store().room_gateway(room_id)
    if not text or not gateway:
        return
    asyncio.create_task(
        bridge.deliver(
            gateway,
            str(message.get("authorName") or ""),
            str(message.get("authorId") or ""),
            text,
        )
    )


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    task: asyncio.Task[None] | None = None
    if bridge.bridge_enabled():
        task = asyncio.create_task(bridge.stream_forever(_accept_bridge))
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="Open GENAI Talk", version="0.1.0", lifespan=_lifespan)


def _auth(request: Request) -> tuple[JSONResponse | None, str, str]:
    header = request.headers
    api_key = header.get("x-api-key")
    if API_KEY and api_key != API_KEY:
        return JSONResponse(status_code=401, content={"error": "invalid api key"}), "", ""
    user_id = header.get("x-user-id")
    groups = header.get("x-user-groups")
    scope = header.get("x-scope")
    if not intauth.verify(
        user_id,
        groups,
        scope,
        header.get("x-user-ts"),
        header.get("x-user-sig"),
        header.get("x-user-tags"),
    ):
        return JSONResponse(status_code=401, content={"error": "invalid internal signature"}), "", ""
    if not user_id or not scope:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), "", ""
    return None, scope, user_id


def _internal(request: Request) -> bool:
    return request.headers.get("x-talk-internal") == "1"


def _display_name(request: Request, user_id: str) -> str:
    raw = unquote(request.headers.get("x-user-name") or "").strip()
    return raw or user_id


def _json_body(request_body: dict | None) -> dict:
    return request_body if isinstance(request_body, dict) else {}


def _call(fn):
    try:
        return JSONResponse(content=fn())
    except TalkError as exc:
        return JSONResponse(status_code=exc.status, content={"error": exc.message})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/config")
def config() -> dict:
    return {
        "enabled": True,
        "stamps": STAMPS,
        "bridge": {
            "enabled": bridge.bridge_enabled(),
            "gateways": bridge.configured_gateways() if bridge.bridge_enabled() else [],
        },
    }


@app.get("/rooms")
def list_rooms(request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return JSONResponse(content={"rooms": get_store().list_rooms(tenant_id, user_id)})


@app.post("/rooms")
async def create_room(request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    body = _json_body(await request.json())
    members = body.get("memberIds") if isinstance(body.get("memberIds"), list) else []
    clean = [item for item in members if isinstance(item, dict)]
    return _call(
        lambda: {
            "room": get_store().create_room(
                tenant_id=tenant_id,
                user_id=user_id,
                display_name=_display_name(request, user_id),
                name=str(body.get("name") or ""),
                members=clean,
            )
        }
    )


@app.get("/rooms/{room_id}")
def get_room(room_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    room = get_store().get_room(tenant_id, user_id, room_id)
    if room is None:
        return JSONResponse(status_code=404, content={"error": "部屋が見つかりません"})
    return JSONResponse(content={"room": room})


@app.patch("/rooms/{room_id}")
async def rename_room(room_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    body = _json_body(await request.json())
    return _call(
        lambda: {
            "room": get_store().rename_room(tenant_id, user_id, room_id, str(body.get("name") or ""))
        }
    )


@app.post("/rooms/{room_id}/bridge")
async def set_bridge(room_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    body = _json_body(await request.json())
    gateway, problem = bridge.choose_gateway(str(body.get("gateway") or ""))
    if problem:
        return JSONResponse(status_code=400, content={"error": problem})
    return _call(lambda: {"room": get_store().set_bridge(tenant_id, user_id, room_id, gateway)})


@app.delete("/rooms/{room_id}")
def delete_room(room_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(lambda: get_store().delete_room(tenant_id, user_id, room_id) or {"ok": True})


@app.post("/rooms/{room_id}/members")
async def add_member(room_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    body = _json_body(await request.json())
    return _call(
        lambda: {
            "room": get_store().add_member(
                tenant_id,
                user_id,
                room_id,
                str(body.get("userId") or ""),
                str(body.get("displayName") or ""),
            )
        }
    )


@app.delete("/rooms/{room_id}/members/{member_id}")
def remove_member(room_id: str, member_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(lambda: {"room": get_store().remove_member(tenant_id, user_id, room_id, member_id)})


@app.post("/rooms/{room_id}/read")
def mark_read(room_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(lambda: get_store().mark_read(tenant_id, user_id, room_id) or {"ok": True})


@app.post("/rooms/{room_id}/typing")
def note_typing(room_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(
        lambda: get_store().note_typing(
            tenant_id, user_id, room_id, _display_name(request, user_id)
        )
        or {"ok": True}
    )


@app.get("/rooms/{room_id}/presence")
def room_presence(room_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(lambda: get_store().presence(tenant_id, user_id, room_id))


@app.post("/rooms/{room_id}/agent-idle")
async def agent_idle(room_id: str, request: Request) -> JSONResponse:
    if not _internal(request):
        return JSONResponse(status_code=403, content={"error": "この操作はできません"})
    err, _tenant_id, _user_id = _auth(request)
    if err:
        return err
    try:
        raw = await request.json()
    except Exception:  # noqa: BLE001
        raw = {}
    searching = bool(raw.get("searching")) if isinstance(raw, dict) else False
    get_store().clear_agent(room_id, searching=searching)
    return JSONResponse(content={"ok": True})


@app.get("/rooms/{room_id}/messages")
def list_messages(room_id: str, request: Request, limit: int = 200) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(lambda: {"messages": get_store().list_messages(tenant_id, user_id, room_id, limit=limit)})


@app.post("/rooms/{room_id}/messages")
async def post_message(room_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    body = _json_body(await request.json())
    files = []
    raw_files = body.get("files") if isinstance(body.get("files"), list) else []
    for item in raw_files:
        if not isinstance(item, dict):
            continue
        try:
            data = base64.b64decode(str(item.get("data") or ""), validate=True)
        except (binascii.Error, ValueError):
            return JSONResponse(status_code=400, content={"error": "添付を読み取れませんでした"})
        files.append(
            {
                "filename": str(item.get("filename") or "file"),
                "mediaType": str(item.get("mediaType") or ""),
                "data": data,
            }
        )
    mentions = body.get("mentionIds") if isinstance(body.get("mentionIds"), list) else []
    response = _call(
        lambda: {
            "message": get_store().post_message(
                tenant_id=tenant_id,
                user_id=user_id,
                display_name=_display_name(request, user_id),
                room_id=room_id,
                body=str(body.get("body") or ""),
                stamp_id=str(body.get("stampId") or ""),
                mention_ids=[str(item) for item in mentions],
                files=files,
                searching=bool(body.get("webSearch")),
            )
        }
    )
    if response.status_code < 300:
        saved = _json_body(json.loads(response.body))
        message = saved.get("message") if isinstance(saved.get("message"), dict) else None
        if message is not None:
            _relay(room_id, message)
    return response


@app.post("/rooms/{room_id}/messages/{message_id}/reactions")
async def react(room_id: str, message_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    body = _json_body(await request.json())
    return _call(
        lambda: {
            "message": get_store().set_reaction(
                tenant_id, user_id, room_id, message_id, str(body.get("stampId") or "")
            )
        }
    )


@app.get("/bookmarks")
def list_bookmarks(request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(lambda: {"bookmarks": get_store().list_bookmarks(tenant_id, user_id)})


@app.post("/bookmarks")
async def add_bookmark(request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    body = _json_body(await request.json())
    return _call(
        lambda: get_store().add_bookmark(
            tenant_id, user_id, str(body.get("roomId") or ""), str(body.get("messageId") or "")
        )
    )


@app.delete("/bookmarks/{message_id}")
def remove_bookmark(message_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(lambda: get_store().remove_bookmark(tenant_id, user_id, message_id))


@app.delete("/rooms/{room_id}/messages/{message_id}")
def delete_message(room_id: str, message_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(
        lambda: {"message": get_store().delete_message(tenant_id, user_id, room_id, message_id)}
    )


@app.get("/rooms/{room_id}/attachments/{attachment_id}")
def download(room_id: str, attachment_id: str, request: Request) -> Response:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    try:
        path, filename = get_store().attachment_path(tenant_id, user_id, room_id, attachment_id)
    except TalkError as exc:
        return JSONResponse(status_code=exc.status, content={"error": exc.message})
    return FileResponse(path, filename=filename)


@app.get("/rooms/{room_id}/attachments/{attachment_id}/preview")
def preview_attachment(room_id: str, attachment_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    try:
        path, filename = get_store().attachment_path(tenant_id, user_id, room_id, attachment_id)
        preview = office_preview(filename, path.read_bytes())
    except TalkError as exc:
        return JSONResponse(status_code=exc.status, content={"error": exc.message})
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    if preview is None:
        return JSONResponse(status_code=400, content={"error": "この形式は画面では表示できません"})
    return JSONResponse(preview)


@app.post("/rooms/{room_id}/agent-messages")
async def agent_message(room_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    if not _internal(request):
        return JSONResponse(status_code=403, content={"error": "内部からのみ記録できます"})
    body = _json_body(await request.json())
    proposal = body.get("proposal") if isinstance(body.get("proposal"), dict) else None
    response = _call(
        lambda: {
            "message": get_store().add_agent_message(
                tenant_id=tenant_id,
                user_id=user_id,
                room_id=room_id,
                body=str(body.get("body") or ""),
                proposal=proposal,
            )
        }
    )
    if response.status_code < 300:
        saved = _json_body(json.loads(response.body))
        message = saved.get("message") if isinstance(saved.get("message"), dict) else None
        if message is not None:
            _relay(room_id, message)
    return response


@app.patch("/rooms/{room_id}/proposals/{proposal_id}")
async def patch_proposal(room_id: str, proposal_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    body = _json_body(await request.json())
    payload = body.get("payload")
    if not isinstance(payload, dict):
        return JSONResponse(status_code=400, content={"error": "提案の内容が不正です"})
    return _call(
        lambda: {
            "proposal": get_store().update_proposal(tenant_id, user_id, room_id, proposal_id, payload)
        }
    )


@app.post("/rooms/{room_id}/proposals/{proposal_id}/cancel")
def cancel_proposal(room_id: str, proposal_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(
        lambda: {"proposal": get_store().cancel_proposal(tenant_id, user_id, room_id, proposal_id)}
    )


@app.get("/rooms/{room_id}/proposals/{proposal_id}")
def get_proposal(room_id: str, proposal_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    return _call(
        lambda: {"proposal": get_store().get_proposal(tenant_id, user_id, room_id, proposal_id)}
    )


@app.post("/rooms/{room_id}/proposals/{proposal_id}/begin")
async def begin_proposal(room_id: str, proposal_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    if not _internal(request):
        return JSONResponse(status_code=403, content={"error": "内部からのみ記録できます"})
    raw = await request.body()
    payload = None
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return JSONResponse(status_code=400, content={"error": "提案の内容が不正です"})
        if isinstance(parsed, dict) and isinstance(parsed.get("payload"), dict):
            payload = parsed["payload"]
    return _call(
        lambda: {
            "proposal": get_store().begin_confirm(
                tenant_id, user_id, room_id, proposal_id, payload
            )
        }
    )


@app.post("/rooms/{room_id}/proposals/{proposal_id}/finish")
async def finish_proposal(room_id: str, proposal_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    if not _internal(request):
        return JSONResponse(status_code=403, content={"error": "内部からのみ記録できます"})
    body = _json_body(await request.json())
    return _call(
        lambda: {
            "proposal": get_store().finish_confirm(
                tenant_id,
                user_id,
                room_id,
                proposal_id,
                str(body.get("targetId") or ""),
                str(body.get("summary") or ""),
            )
        }
    )


@app.post("/rooms/{room_id}/proposals/{proposal_id}/abort")
def abort_proposal(room_id: str, proposal_id: str, request: Request) -> JSONResponse:
    err, tenant_id, user_id = _auth(request)
    if err:
        return err
    if not _internal(request):
        return JSONResponse(status_code=403, content={"error": "内部からのみ記録できます"})
    return _call(lambda: get_store().abort_confirm(tenant_id, user_id, room_id, proposal_id) or {"ok": True})
