"""公開データのカタログ、解析、整形を提供する内部 API。"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import time
import zipfile
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path as PathParam, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import ods, trial
from .access import Actor, actor, scope_dir, signing_secret
from .analysis import AnalysisPlan, ModelUnavailable, csv_bytes, propose_analysis, run_analysis
from .catalog import Catalog, CatalogError
from .cleaning import CleaningOptions, inspect_cleaning
from .contracts import DatasetDetail, DatasetPage, NaturalSearchResult
from .natural_search import propose_queries

APP_NAME = "Open GENAI Open Data"
ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$"
Scope = Annotated[Actor, Depends(actor)]
ResourceId = Annotated[str, PathParam(pattern=ID_PATTERN)]
CONFIRM_TTL = 900
FILE_TYPES = {
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

app = FastAPI(title=APP_NAME, version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(HTTPException)
async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _exc: RequestValidationError) -> JSONResponse:
    # 自由入力や無効なフィールドの値をエラー応答・ログに載せない。
    return JSONResponse({"error": "入力項目の形式を確認してください。"}, status_code=422)


@app.exception_handler(CatalogError)
async def unavailable_catalog(_request: Request, _exc: CatalogError) -> JSONResponse:
    return JSONResponse({"error": "カタログを利用できません。管理者にお問い合わせください。"}, status_code=503)


class ResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resourceId: str = Field(pattern=ID_PATTERN)


class NaturalSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)


class ProposalRequest(ResourceRequest):
    question: str = Field(min_length=1, max_length=500)


class AnalysisRequest(ResourceRequest):
    plan: AnalysisPlan
    version: str | None = Field(default=None, min_length=1, max_length=128)


class CleaningRequest(ResourceRequest):
    options: CleaningOptions


class CleaningExportRequest(CleaningRequest):
    confirmation: str = Field(min_length=1, max_length=96)


def _catalog(who: Actor) -> Catalog:
    return Catalog(scope_dir(who.scope) / "catalog.db")


def _asset_format(asset: dict) -> str:
    return str(asset.get("format") or "").lower().lstrip(".")


def _asset(who: Actor, resource_id: str) -> dict:
    row = _catalog(who).asset(resource_id)
    if not row:
        raise HTTPException(404, "対象の公開ファイルが見つかりません。")
    return row


def _source(row: dict) -> dict:
    return {
        key: row.get(key)
        for key in ("title", "sourceUrl", "version", "updatedAt", "acquiredAt", "license")
    }


def _download(content: bytes, filename: str, media_type: str = "text/csv") -> Response:
    return Response(
        content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/health", include_in_schema=False)
def health() -> dict:
    if not signing_secret():
        raise HTTPException(503, "内部署名が未設定です")
    return {"status": "ok"}


@app.get("/config")
def config(who: Scope) -> dict:
    return {"enabled": True, "canExportMetrics": who.can_export_metrics}


@app.get("/openapi.json", include_in_schema=False)
def schema(_who: Scope) -> dict:
    spec = app.openapi()
    spec["servers"] = [{"url": "/api/open-data"}]
    spec.setdefault("components", {})["securitySchemes"] = {
        "OpenGenAI": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"},
    }
    spec["security"] = [{"OpenGenAI": []}]
    return spec


def _summary(item: dict) -> dict:
    return {
        **{key: value for key, value in item.items() if key != "resources"},
        "resourceCount": len(item["resources"]),
    }


def _model_options() -> dict[str, str]:
    return {
        "model": os.environ.get("OPEN_DATA_MODEL", "").strip(),
        "base_url": os.environ.get("OPEN_DATA_OPENAI_BASE_URL") or (
            os.environ.get("OLLAMA_BASE_URL", "http://host.docker.internal:11434").rstrip("/") + "/v1"
        ),
        "api_key": os.environ.get("OPEN_DATA_OPENAI_API_KEY", ""),
    }


@app.get("/datasets", response_model=DatasetPage)
def datasets(
    who: Scope,
    q: str = Query("", max_length=250),
    category: str = Query("", max_length=120),
    format: str = Query("", max_length=32),
    year: str = Query("", max_length=16),
    offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(30, ge=1, le=100),
    normalized: bool = True,
) -> dict:
    page = _catalog(who).search(q, category, format, year, offset, limit, normalized=normalized)
    page["items"] = [_summary(item) for item in page["items"]]
    return page


@app.post("/catalog/search", response_model=NaturalSearchResult)
async def natural_search(body: NaturalSearchRequest, who: Scope) -> dict:
    question = body.question.strip()
    if not question:
        raise HTTPException(422, "探したい資料を入力してください。")
    try:
        queries = await propose_queries(question, **_model_options())
    except ModelUnavailable:
        raise HTTPException(503, "自然文検索を利用できません。キーワードで検索できます。") from None
    result = await run_in_threadpool(_catalog(who).search_natural, queries)
    return {**result, "items": [_summary(item) for item in result["items"]], "queries": queries}


@app.get("/datasets/{dataset_id}", response_model=DatasetDetail)
def detail(
    dataset_id: ResourceId,
    who: Scope,
    resourceOffset: int = Query(0, ge=0, le=1_000_000),
    resourceLimit: int = Query(30, ge=1, le=100),
) -> dict:
    item = _catalog(who).detail(dataset_id)
    if item is None:
        raise HTTPException(404, "データセットが見つかりません。")
    return {
        **_summary(item),
        "resources": item["resources"][resourceOffset: resourceOffset + resourceLimit],
        "resourceOffset": resourceOffset,
        "resourceLimit": resourceLimit,
    }


@app.get("/assets")
def assets(who: Scope) -> dict:
    items = _catalog(who).assets()
    fields = (*_source({}), "id", "datasetId", "format", "columns", "analysisEnabled")
    return {"items": [{key: row.get(key) for key in fields} for row in items]}


@app.get(
    "/resources/{resource_id}/file",
    response_class=FileResponse,
    responses={200: {"content": {typ: {"schema": {"type": "string", "format": "binary"}} for typ in FILE_TYPES.values()}}},
)
def resource_file(resource_id: ResourceId, who: Scope) -> FileResponse:
    item = _asset(who, resource_id)
    fmt = _asset_format(item)
    if fmt not in FILE_TYPES:
        raise HTTPException(404, "対象の公開ファイルが見つかりません。")
    return FileResponse(item["path"], media_type=FILE_TYPES[fmt], filename=f"source.{fmt}")


@app.post("/analysis/propose")
async def proposal(body: ProposalRequest, who: Scope) -> dict:
    options = _model_options()
    if not options["model"]:
        raise HTTPException(503, "自然文解析用のモデルが未設定です。選択式で集計できます。")
    # ファイル内容はモデルに送らない。確認と型検証は実行時にも行う。
    item = _catalog(who).asset(body.resourceId)
    if not item or not item.get("analysisEnabled"):
        raise HTTPException(404, "集計できる公開データを選んでください。")
    try:
        return await propose_analysis(item, body.question, **options)
    except ModelUnavailable:
        raise HTTPException(503, "自然文解析を利用できません。条件を選んで集計できます。") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def _analysis(body: AnalysisRequest, who: Actor) -> dict:
    item = _asset(who, body.resourceId)
    if body.version is not None and body.version != item["version"]:
        raise HTTPException(409, "データの版が変わりました。データを選び直してください。")
    try:
        return run_analysis(item, body.plan)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post("/analysis/run")
def analysis(body: AnalysisRequest, who: Scope) -> dict:
    return _analysis(body, who)


@app.post("/analysis/export", response_class=Response)
def analysis_export(body: AnalysisRequest, who: Scope) -> Response:
    try:
        content = csv_bytes(_analysis(body, who))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return _download(content, "analysis.csv")


def _clean(item: dict, options: CleaningOptions, *, score: bool = True) -> tuple[dict, bytes | None]:
    try:
        return inspect_cleaning(item, options, score=score)
    except (ValueError, zipfile.BadZipFile):
        raise HTTPException(422, "ファイルまたは選択した整形条件を確認してください。") from None


def _confirmation(who: Actor, item: dict, options: CleaningOptions, output: bytes, expires: int) -> str:
    payload = json.dumps(
        [who.scope, who.user_id, item["id"], item.get("version"), item["sha256"],
         options.model_dump(mode="json"), hashlib.sha256(output).hexdigest(), expires],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    digest = hmac.new(signing_secret(), b"open-data-cleaning\n" + payload, hashlib.sha256).hexdigest()
    return f"{expires}.{digest}"


@app.post("/cleaning/preview")
def cleaning_preview(body: CleaningRequest, who: Scope) -> dict:
    item = _asset(who, body.resourceId)
    result, output = _clean(item, body.options)
    result["source"] = _source(item)
    if "odsProfile" in item:
        result["ods"] = ods.inspect_csv(ods.OdsProfile.model_validate(item["odsProfile"]), output)
    if result["canExport"] and output is not None:
        result["confirmation"] = _confirmation(
            who, item, body.options, output, int(time.time()) + CONFIRM_TTL
        )
    return result


@app.post("/cleaning/export", response_class=Response)
def cleaning_export(body: CleaningExportRequest, who: Scope) -> Response:
    expires, sep, sig = body.confirmation.partition(".")
    now = int(time.time())
    if (
        not sep or not expires.isascii() or not expires.isdigit() or len(expires) > 12
        or not now <= int(expires) <= now + CONFIRM_TTL or len(sig) != 64
    ):
        raise HTTPException(409, "整形結果を再プレビューしてください。")
    item = _asset(who, body.resourceId)
    result, output = _clean(item, body.options, score=False)
    if (
        not result["canExport"] or output is None
        or not hmac.compare_digest(
            _confirmation(who, item, body.options, output, int(expires)).encode(),
            body.confirmation.encode(),
        )
    ):
        raise HTTPException(409, "整形結果を再プレビューしてください。")
    trial.record_export(
        scope_dir(who.scope), item["id"], item.get("version"), item["sha256"],
        hashlib.sha256(output).hexdigest(), result["changes"],
    )
    return _download(output, "cleaned.csv")


@app.post("/trial/events", status_code=201)
def trial_event(body: trial.TrialEvent, who: Scope) -> dict:
    trial.record_event(scope_dir(who.scope), body)
    return {"recorded": True}


@app.get("/trial/events.csv", response_class=Response)
def trial_csv(who: Scope) -> Response:
    if not who.can_export_metrics:
        raise HTTPException(403, "試用評価を出力する権限がありません。")
    return _download(trial.events_csv(scope_dir(who.scope)), "trial-events.csv")


@app.get("/trial/evidence.zip", response_class=Response)
def trial_evidence(who: Scope) -> Response:
    if not who.can_export_metrics:
        raise HTTPException(403, "試用評価を出力する権限がありません。")
    directory = scope_dir(who.scope)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("trial-events.csv", trial.events_csv(directory))
        archive.writestr("cleaning-exports.jsonl", trial.exports_jsonl(directory))
    return _download(output.getvalue(), "trial-evidence.zip", "application/zip")
