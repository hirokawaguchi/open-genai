import csv
import hashlib
import hmac
import io
import json
import shutil
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.catalog import import_snapshot
from app.main import app

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
SECRET = "example-test-only-signing-key"
USER = "staff@example.jp"
RESOURCE = "sample-population-csv"
DATASET = "sample-population"


def signed(*, scope="tenant-one", user=USER, groups="", when=None):
    stamp = str(int(time.time()) if when is None else when)
    canonical = "\n".join((user, groups, scope, "", stamp))
    return {
        "x-api-key": "test-key",
        "x-user-id": user,
        "x-user-groups": groups,
        "x-scope": scope,
        "x-user-ts": stamp,
        "x-user-sig": hmac.digest(SECRET.encode(), canonical.encode(), "sha256").hex(),
    }


@pytest.fixture
def trial(tmp_path, monkeypatch):
    monkeypatch.setenv("OPEN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("INTERNAL_SIGNING_SECRET", SECRET)
    monkeypatch.setenv("RAG_API_KEY", "test-key")
    monkeypatch.delenv("OPEN_DATA_MODEL", raising=False)
    db = tmp_path / "tenant-one" / "catalog.db"
    import_snapshot(db, SAMPLES / "manifest.json")
    with TestClient(app) as client:
        yield client, db


def test_internal_auth_scope_and_bearer_contract(trial, monkeypatch):
    client, _ = trial
    assert client.get("/health").status_code == 200
    assert client.get("/datasets").status_code == 401
    assert client.get("/datasets", headers={**signed(), "x-scope": "tenant-two"}).status_code == 401
    assert client.get("/datasets", headers={**signed(), "x-user-groups": "OpenDataEvaluator"}).status_code == 401
    assert client.get("/datasets", headers=signed(when=int(time.time()) - 3600)).status_code == 401
    assert client.get("/datasets", headers=signed(scope="tenant-two")).json()["total"] == 0
    r = client.get("/openapi.json", headers=signed())
    assert r.status_code == 200
    spec = r.json()
    assert spec["security"] == [{"OpenGenAI": []}]
    assert spec["servers"] == [{"url": "/api/open-data"}]
    assert "/resources/{resource_id}/file" in spec["paths"]
    assert "x-user-sig" not in r.text
    monkeypatch.delenv("INTERNAL_SIGNING_SECRET")
    assert client.get("/health").status_code == 503
    assert client.get("/datasets", headers=signed()).status_code == 503


def test_catalog_metadata_and_allowlisted_files(trial):
    client, _ = trial
    headers = signed()
    datasets = client.get("/datasets", params={"q": "人口", "format": "ＣＳＶ"}, headers=headers)
    assert datasets.status_code == 200
    summary = datasets.json()["items"][0]
    assert summary["id"] == DATASET and summary["resourceCount"] == 2 and "resources" not in summary
    detail = client.get(f"/datasets/{DATASET}", headers=headers).json()
    assert any(item["id"] == RESOURCE and item["hasFile"] for item in detail["resources"])
    paged = client.get(f"/datasets/{DATASET}?resourceOffset=1&resourceLimit=1", headers=headers).json()
    assert paged["resourceCount"] == 2 and len(paged["resources"]) == 1
    assert paged["resources"][0]["id"] == "sample-population-notes"
    assets = client.get("/assets", headers=headers).json()["items"]
    assert [item["id"] for item in assets] == [RESOURCE]
    assert "path" not in assets[0] and "sha256" not in assets[0]
    data = client.get(f"/resources/{RESOURCE}/file", headers=headers)
    assert data.status_code == 200
    assert data.content == (SAMPLES / "population.csv").read_bytes()
    assert "attachment" in data.headers["content-disposition"]
    assert client.get("/resources/sample-population-notes/file", headers=headers).status_code == 404
    assert client.get(f"/resources/{RESOURCE}/file", headers=signed(scope="tenant-two")).status_code == 404


def test_natural_catalog_search_uses_only_real_scoped_records(trial, monkeypatch):
    client, _ = trial
    path = "/catalog/search"
    body = {"question": " 調査したい地域の住民数を月ごとに比べたい "}
    assert client.post(path, json=body).status_code == 401
    assert client.post(path, headers=signed(), json=body).status_code == 503

    queries = ["見つからない候補", "人口", "人口 世帯数"]

    async def propose(question, **options):
        assert question == body["question"].strip()
        assert options["model"] == "test-provider"
        return queries

    monkeypatch.setenv("OPEN_DATA_MODEL", "test-provider")
    monkeypatch.setattr("app.main.propose_queries", propose)
    result = client.post(path, headers=signed(), json=body)
    assert result.status_code == 200
    assert result.json()["queries"] == queries
    assert [item["id"] for item in result.json()["items"]] == [DATASET]
    assert not result.json()["hasMore"]
    assert result.json()["version"]
    assert "resources" not in result.json()["items"][0]
    assert client.post(path, headers=signed(scope="tenant-two"), json=body).json()["items"] == []
    queries.clear()
    empty = client.post(path, headers=signed(), json=body).json()
    assert empty["items"] == [] and empty["queries"] == []
    assert client.post(path, headers=signed(), json={"question": " "}).status_code == 422
    assert client.post(path, headers=signed(), json={**body, "scope": "tenant-two"}).status_code == 422


def test_selectable_analysis_and_model_failure(trial, monkeypatch):
    client, _ = trial
    headers = signed()
    body = {
        "resourceId": RESOURCE,
        "plan": {
            "operation": "sum", "measure": "人口", "groupBy": "集計日", "chart": "line",
            "filters": [{"column": "集計日", "operator": "gte", "value": "2025-02-01"}],
        },
    }
    data = client.post("/analysis/run", headers=headers, json=body)
    assert data.status_code == 200
    assert data.json()["rows"] == [["2025-02-01", 2598], ["2025-03-01", 2617]]
    assert data.json()["chart"] == "line" and data.json()["unit"] == "人"
    assert data.json()["source"]["sourceUrl"] == "https://example.jp/open-data/population.csv"
    download = client.post("/analysis/export", headers=headers, json=body)
    result = list(csv.reader(io.StringIO(download.text)))
    assert result[-1] == ["2025-03-01", "2617"]
    stale = client.post("/analysis/export", headers=headers, json={**body, "version": "outdated"})
    assert stale.status_code == 409
    prompt = {"resourceId": RESOURCE, "question": "2月以降の人口推移"}
    assert client.post("/analysis/propose", headers=headers, json=prompt).status_code == 503

    async def propose(asset, question, *, base_url, model, api_key):
        assert asset["id"] == RESOURCE and question == prompt["question"]
        assert base_url == "https://inference.example.jp/v1" and model == "test-provider"
        return {"plan": body["plan"], "clarification": None}

    monkeypatch.setenv("OPEN_DATA_MODEL", "test-provider")
    monkeypatch.setenv("OPEN_DATA_OPENAI_BASE_URL", "https://inference.example.jp/v1")
    monkeypatch.setattr("app.main.propose_analysis", propose)
    assert client.post("/analysis/propose", headers=headers, json=prompt).json()["plan"] == body["plan"]
    bad = client.post("/analysis/run", headers=headers, json={**body, "sql": "unexpected-value"})
    assert bad.status_code == 422 and "unexpected-value" not in bad.text


def test_cleaning_confirmation_is_bound_and_history_deduplicates(trial):
    client, db = trial
    headers = signed()
    body = {"resourceId": RESOURCE, "options": {"renameColumns": {"3": "人口（人）"}}}
    response = client.post("/cleaning/preview", headers=headers, json=body)
    assert response.status_code == 200
    preview = response.json()
    assert preview["canExport"] and preview["before"][0][2] == "人口"
    assert preview["after"][0][2] == "人口（人）"
    assert preview["scores"]["engine"] == "Harunobu" and preview["scores"]["ai"] is False
    export_body = {**body, "confirmation": preview["confirmation"]}
    bad_options = {**export_body, "options": {}}
    assert client.post("/cleaning/export", headers=headers, json=bad_options).status_code == 409
    other_user = signed(user="other@example.jp")
    assert client.post("/cleaning/export", headers=other_user, json=export_body).status_code == 409
    for _ in range(2):
        download = client.post("/cleaning/export", headers=headers, json=export_body)
        assert download.status_code == 200 and "人口（人）" in download.text
    assert client.get("/trial/evidence.zip", headers=headers).status_code == 403
    evaluator = signed(groups="OpenDataEvaluator")
    evidence = client.get("/trial/evidence.zip", headers=evaluator)
    with zipfile.ZipFile(io.BytesIO(evidence.content)) as archive:
        records = archive.read("cleaning-exports.jsonl").splitlines()
    assert len(records) == 1
    info = json.loads(records[0])
    assert info["outputSha256"] == hashlib.sha256(download.content).hexdigest()
    assert USER.encode() not in records[0] and "人口（人）".encode() not in records[0]
    # 原本を変更していない。もし壊れた場合、既存の確認でも配布しない。
    original = client.get(f"/resources/{RESOURCE}/file", headers=headers).content
    assert original == (SAMPLES / "population.csv").read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    path = db.with_name("catalog.db.assets") / digest
    path.chmod(0o644)
    path.write_bytes(b"changed")
    assert client.post("/cleaning/export", headers=headers, json=export_body).status_code in {404, 409}


def test_trial_metrics_do_not_accept_free_text_and_are_scope_local(trial):
    client, _ = trial
    event = {
        "feature": "catalog", "variant": "raw", "taskCode": "Find-01",
        "success": True, "elapsedSeconds": 24.5, "reworkSeconds": 1.5,
    }
    headers = signed()
    assert client.post("/trial/events", headers=headers, json=event).status_code == 201
    natural = {**event, "variant": "natural"}
    assert client.post("/trial/events", headers=headers, json=natural).status_code == 201
    assert client.post("/trial/events", headers=headers, json={**natural, "feature": "analysis"}).status_code == 422
    assert client.post("/trial/events", headers=headers, json={**event, "user": USER}).status_code == 422
    assert client.post("/trial/events", headers=headers, json={**event, "reworkSeconds": 25}).status_code == 422
    assert client.get("/trial/events.csv", headers=headers).status_code == 403
    evaluator = signed(groups="OpenDataEvaluator")
    rows = list(csv.reader(io.StringIO(client.get("/trial/events.csv", headers=evaluator).text)))
    assert rows[-2] == ["catalog", "natural", "Find-01", "1", "24.5", "1.5"]
    assert rows[-1] == ["catalog", "raw", "Find-01", "1", "24.5", "1.5"]
    other = signed(groups="OpenDataEvaluator", scope="tenant-two")
    assert "Find-01" not in client.get("/trial/events.csv", headers=other).text


def test_scoped_standard_profile_checks_output_without_changing_values(trial, tmp_path):
    client, db = trial
    snapshot = tmp_path / "profile-snapshot"
    shutil.copytree(SAMPLES, snapshot)
    manifest_path = snapshot / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["version"] = "example-ods-profile-v1"
    manifest["assets"][0]["odsProfile"] = {
        "name": "試験用項目定義",
        "version": "2025-01",
        "sourceUrl": "https://example.jp/ods/definition",
        "columns": [
            {"name": "計測日", "type": "date", "required": True},
            {"name": "人口", "type": "integer", "required": True},
        ],
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    import_snapshot(db, manifest_path)
    headers = signed()
    preview = client.post("/cleaning/preview", headers=headers, json={"resourceId": RESOURCE, "options": {}}).json()
    assert preview["ods"]["status"] == "needs-review"
    assert preview["ods"]["issues"][0]["code"] == "ods_missing_column"
    renamed = client.post("/cleaning/preview", headers=headers, json={
        "resourceId": RESOURCE, "options": {"renameColumns": {"2": "計測日"}},
    }).json()
    assert renamed["ods"]["status"] == "matches-configured-rules"
    assert renamed["after"][1][1] == "2025-01-01"
