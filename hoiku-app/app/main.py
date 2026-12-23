"""保育所入所選考。点数・転園・きょうだい条件を守って割り当てる。

Compose では profiles: ["hoiku"] でオプション起動する。
画面は genai-web の /hoiku。backend が JWT のあと HMAC 付きでプロキシする。
"""

from __future__ import annotations

import os
from urllib.parse import quote

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from . import engine, intauth, store
from .errors import HoikuError

API_KEY = os.environ.get("RAG_API_KEY", "local-rag-key")

app = FastAPI(title="Open GENAI Hoiku", version="0.1.0")


class TitleBody(BaseModel):
    title: str = ""


class MappingBody(BaseModel):
    mapping: dict = {}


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


def _error(exc: HoikuError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": exc.message})


def _download(filename: str, data: bytes) -> Response:
    quoted = quote(filename)
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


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
    content: dict = {
        "enabled": True,
        "mapping": engine.default_mapping(),
        "maxBytes": store._max_bytes(),
    }
    rules = engine.data_rules()
    if rules:
        content["dataRules"] = rules
    return JSONResponse(content=content)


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
    try:
        return JSONResponse(content=store.create_case(x_scope or "", x_user_id or "", body.title))
    except HoikuError as exc:
        return _error(exc)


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
    try:
        result = store.rename(x_scope or "", x_user_id or "", case_id, body.title)
    except HoikuError as exc:
        return _error(exc)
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


@app.post("/cases/{case_id}/mapping")
def save_mapping(
    case_id: str,
    body: MappingBody,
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
    result = store.save_mapping(x_scope or "", x_user_id or "", case_id, body.mapping)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content=result)


@app.post("/cases/{case_id}/files")
async def save_file(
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
    form = await request.form()
    kind = str(form.get("kind") or "")
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        return JSONResponse(status_code=400, content={"error": "ファイルを選んでください。"})
    raw = await upload.read()
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    try:
        result = store.save_file(
            x_scope or "",
            x_user_id or "",
            case_id,
            kind,
            getattr(upload, "filename", None) or "document",
            raw,
        )
    except HoikuError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content=result)


@app.post("/cases/{case_id}/sample")
def load_sample(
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
        result = store.load_sample(x_scope or "", x_user_id or "", case_id)
    except HoikuError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content=result)


@app.post("/cases/{case_id}/validate")
def validate_case(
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
        result = store.validate_case(x_scope or "", x_user_id or "", case_id)
    except HoikuError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content=result)


@app.post("/cases/{case_id}/match")
def match_case(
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
        result = store.match_case(x_scope or "", x_user_id or "", case_id)
    except HoikuError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content=result)


@app.get("/cases/{case_id}/files/{kind}")
def download_file(
    case_id: str,
    kind: str,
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
    try:
        found = store.source_file(x_scope or "", x_user_id or "", case_id, kind)
    except HoikuError as exc:
        return _error(exc)
    if found is None:
        return JSONResponse(status_code=404, content={"error": "ファイルがありません。"})
    return _download(found[0], found[1])
