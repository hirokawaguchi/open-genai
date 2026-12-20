"""公用文点検。機械で拾える表記だけを候補として出す。

Compose では profiles: ["kouyoubun"] でオプション起動する。
画面は genai-web の /kouyoubun。backend が JWT のあと HMAC 付きでプロキシする。
"""

from __future__ import annotations

import os
from urllib.parse import quote

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from . import intauth, store
from .errors import KouyoubunError

API_KEY = os.environ.get("RAG_API_KEY", "local-rag-key")

app = FastAPI(title="Open GENAI Kouyoubun", version="0.1.0")


class TitleBody(BaseModel):
    title: str = ""


class SourceBody(BaseModel):
    text: str = ""
    sourceName: str = "貼り付け"


class InspectBody(BaseModel):
    profile: str = "standard"
    noKanji: bool = False
    kind: str = "auto"


def _check_key(x_api_key: str | None) -> JSONResponse | None:
    if API_KEY and x_api_key != API_KEY:
        return JSONResponse(status_code=401, content={"error": "invalid api key"})
    return None


def _verify(
    x_api_key: str | None,
    x_user_id: str | None,
    x_user_groups: str | None,
    x_scope: str | None,
    x_user_ts: str | None,
    x_user_sig: str | None,
    x_user_tags: str | None,
) -> JSONResponse | None:
    err = _check_key(x_api_key)
    if err:
        return err
    if not intauth.verify(x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags):
        return JSONResponse(status_code=401, content={"error": "invalid internal signature"})
    if not x_user_id or not x_scope:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    return None


def _error(exc: KouyoubunError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": exc.message})


def _headers(
    x_api_key: str | None,
    x_user_id: str | None,
    x_user_groups: str | None,
    x_scope: str | None,
    x_user_ts: str | None,
    x_user_sig: str | None,
    x_user_tags: str | None,
) -> JSONResponse | None:
    return _verify(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)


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
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    return JSONResponse(content={"enabled": True})


@app.get("/cases")
def list_cases(
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    return JSONResponse(content=store.list_cases(x_scope or "", x_user_id or ""))


@app.post("/cases")
def create_case(
    body: TitleBody,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    return JSONResponse(content=store.create_case(x_scope or "", x_user_id or "", body.title))


@app.get("/cases/{case_id}")
def get_case(
    case_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    result = store.get_case(x_scope or "", x_user_id or "", case_id)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content=result)


@app.patch("/cases/{case_id}")
def rename_case(
    case_id: str,
    body: TitleBody,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    result = store.rename(x_scope or "", x_user_id or "", case_id, body.title)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content=result)


@app.delete("/cases/{case_id}")
def delete_case(
    case_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    if not store.delete(x_scope or "", x_user_id or "", case_id):
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content={"ok": True})


@app.put("/cases/{case_id}/source")
async def save_source(
    case_id: str,
    request: Request,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    content_type = (request.headers.get("content-type") or "").lower()
    try:
        if "multipart/form-data" in content_type:
            form = await request.form()
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise KouyoubunError("ファイルを選んでください。")
            raw = await upload.read()
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
            result = store.save_source(
                x_scope or "",
                x_user_id or "",
                case_id,
                filename=getattr(upload, "filename", None) or "document",
                raw=raw,
            )
        else:
            payload = await request.json()
            body = SourceBody.model_validate(payload if isinstance(payload, dict) else {})
            result = store.save_source(
                x_scope or "",
                x_user_id or "",
                case_id,
                text=body.text,
                filename=body.sourceName,
            )
    except KouyoubunError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content=result)


@app.post("/cases/{case_id}/inspect")
def inspect_case(
    case_id: str,
    body: InspectBody,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    try:
        result = store.inspect_case(
            x_scope or "",
            x_user_id or "",
            case_id,
            profile=body.profile,
            kanji=not body.noKanji,
            kind=body.kind,
        )
    except KouyoubunError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content=result)


@app.post("/cases/{case_id}/fix")
def fix_case(
    case_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    try:
        result = store.fix_case(x_scope or "", x_user_id or "", case_id)
    except KouyoubunError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content=result)


def _download(filename: str, data: bytes) -> Response:
    quoted = quote(filename)
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


@app.get("/cases/{case_id}/files/source")
def download_source(
    case_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> Response:
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    found = store.source_file(x_scope or "", x_user_id or "", case_id)
    if found is None:
        return JSONResponse(status_code=404, content={"error": "原稿がありません。"})
    return _download(found[0], found[1])


@app.get("/cases/{case_id}/files/fixed")
def download_fixed(
    case_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> Response:
    err = _headers(x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags)
    if err:
        return err
    found = store.fixed_file(x_scope or "", x_user_id or "", case_id)
    if found is None:
        return JSONResponse(status_code=404, content={"error": "機械修正の結果がありません。"})
    return _download(found[0], found[1])
