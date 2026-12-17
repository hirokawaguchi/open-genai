"""文書比較。Word と文字入り PDF をブロック単位で比べる。

Compose では profiles: ["docdiff"] でオプション起動する。
画面は genai-web の /docdiff。backend が JWT のあと HMAC 付きでプロキシする。
"""

from __future__ import annotations

import os
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Header, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from docdiff import build_xlsx
from docdiff.errors import DocDiffError

from . import intauth, store

API_KEY = os.environ.get("RAG_API_KEY", "local-rag-key")

app = FastAPI(title="Open GENAI Docdiff", version="0.1.0")


class RerunBody(BaseModel):
    ignoreNumbering: bool = True
    wordRevisions: str = "accepted"
    includeChrome: bool = False


class TitleBody(BaseModel):
    title: str = ""


class DecisionBody(BaseModel):
    id: str
    adopted: bool


class ReleaseBody(BaseModel):
    oldVersion: str = ""
    newVersion: str = ""
    revisedOn: str = ""
    decisions: list[DecisionBody] = []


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


def _flag(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _error(exc: DocDiffError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": exc.message})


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
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    return JSONResponse(content={"enabled": True})


@app.post("/comparisons")
def create_comparison(
    body: TitleBody,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        result = store.create_case(
            tenant_id=x_scope or "",
            user_id=x_user_id or "",
            title=body.title,
        )
    except DocDiffError as exc:
        return _error(exc)
    return JSONResponse(content=result)


@app.patch("/comparisons/{comparison_id}")
def rename_comparison(
    comparison_id: str,
    body: TitleBody,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        result = store.rename(x_scope or "", x_user_id or "", comparison_id, body.title)
    except DocDiffError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "比較が見つかりません。"})
    return JSONResponse(content=result)


@app.post("/comparisons/{comparison_id}/run")
async def run_comparison(
    comparison_id: str,
    old: UploadFile = File(...),
    new: UploadFile = File(...),
    ignoreNumbering: str | None = Form(default=None),
    wordRevisions: str = Form(default="accepted"),
    includeChrome: str | None = Form(default=None),
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        result = store.run(
            x_scope or "",
            x_user_id or "",
            comparison_id,
            old_name=old.filename or "old",
            old_bytes=await old.read(),
            new_name=new.filename or "new",
            new_bytes=await new.read(),
            ignore_numbering=_flag(ignoreNumbering, True),
            word_revisions=wordRevisions or "accepted",
            include_chrome=_flag(includeChrome, False),
        )
    except DocDiffError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "比較が見つかりません。"})
    return JSONResponse(content=result)


@app.get("/comparisons")
def list_comparisons(
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    return JSONResponse(content=store.list_summaries(x_scope or "", x_user_id or ""))


@app.get("/comparisons/{comparison_id}")
def get_comparison(
    comparison_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    result = store.get(x_scope or "", x_user_id or "", comparison_id)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "比較が見つかりません。"})
    return JSONResponse(content=result)


@app.post("/comparisons/{comparison_id}/rerun")
async def rerun_comparison(
    comparison_id: str,
    body: RerunBody,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        result = store.rerun(
            x_scope or "",
            x_user_id or "",
            comparison_id,
            ignore_numbering=body.ignoreNumbering,
            word_revisions=body.wordRevisions,
            include_chrome=body.includeChrome,
        )
    except DocDiffError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "比較が見つかりません。"})
    return JSONResponse(content=result)


@app.get("/comparisons/{comparison_id}/files/{side}")
def download_file(
    comparison_id: str,
    side: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> Response:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    found = store.original_file(x_scope or "", x_user_id or "", comparison_id, side)
    if found is None:
        return JSONResponse(status_code=404, content={"error": "ファイルが見つかりません。"})
    name, data = found
    media = (
        "application/pdf"
        if name.lower().endswith(".pdf")
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return Response(
        content=data,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
    )


@app.post("/comparisons/{comparison_id}/judge")
def judge_comparison(
    comparison_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        result = store.judge_diffs(x_scope or "", x_user_id or "", comparison_id)
    except DocDiffError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "比較が見つかりません。"})
    return JSONResponse(content=result)


@app.get("/comparisons/{comparison_id}/images/{side}/{index}")
def get_image(
    comparison_id: str,
    side: str,
    index: int,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> Response:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    found = store.embedded_image(x_scope or "", x_user_id or "", comparison_id, side, index)
    if found is None:
        return JSONResponse(status_code=404, content={"error": "画像が見つかりません。"})
    data, media = found
    return Response(content=data, media_type=media)


@app.get("/comparisons/{comparison_id}/pages/{side}/{page}")
def get_page(
    comparison_id: str,
    side: str,
    page: int,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> Response:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    image = store.page_png(x_scope or "", x_user_id or "", comparison_id, side, page)
    if image is None:
        return JSONResponse(status_code=404, content={"error": "ページが見つかりません。"})
    return Response(content=image, media_type="image/png")


@app.get("/comparisons/{comparison_id}/export")
def export_comparison(
    comparison_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> Response:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    result = store.get(x_scope or "", x_user_id or "", comparison_id)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "比較が見つかりません。"})
    if not result.get("compared"):
        return JSONResponse(status_code=400, content={"error": "まだ比較していません。"})
    data = build_xlsx(result)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="revision.xlsx"'},
    )


@app.patch("/comparisons/{comparison_id}/release")
def save_comparison_release(
    comparison_id: str,
    body: ReleaseBody,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    try:
        result = store.save_release(
            x_scope or "",
            x_user_id or "",
            comparison_id,
            old_version=body.oldVersion,
            new_version=body.newVersion,
            revised_on=body.revisedOn,
            decisions=[{"id": item.id, "adopted": item.adopted} for item in body.decisions],
        )
    except DocDiffError as exc:
        return _error(exc)
    if result is None:
        return JSONResponse(status_code=404, content={"error": "比較が見つかりません。"})
    return JSONResponse(content=result)


@app.delete("/comparisons/{comparison_id}")
def delete_comparison(
    comparison_id: str,
    x_api_key: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_user_groups: str | None = Header(default=None),
    x_scope: str | None = Header(default=None),
    x_user_ts: str | None = Header(default=None),
    x_user_sig: str | None = Header(default=None),
    x_user_tags: str | None = Header(default=None),
) -> JSONResponse:
    err = _verify(
        x_api_key, x_user_id, x_user_groups, x_scope, x_user_ts, x_user_sig, x_user_tags
    )
    if err:
        return err
    if not store.delete(x_scope or "", x_user_id or "", comparison_id):
        return JSONResponse(status_code=404, content={"error": "比較が見つかりません。"})
    return JSONResponse(content={"ok": True})
