"""保育所入所選考 API。案件は利用者と棟で分ける。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import load_service_module

HEADERS = {
    "x-api-key": "k",
    "x-user-id": "user-a",
    "x-user-groups": "UserGroup",
    "x-scope": "tenant-a",
    "x-user-tags": "",
}

SAMPLE = Path(__file__).resolve().parents[1] / "hoiku-app" / "sample"
OVERLAY = Path(__file__).resolve().parent / "fixtures" / "hoiku-overlay"


def _base_env(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOIKU_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HOIKU_DB_PATH", str(tmp_path / "hoiku.db"))
    monkeypatch.setenv("INTERNAL_SIGNING_SECRET", "")
    monkeypatch.setenv("RAG_API_KEY", "k")
    monkeypatch.setenv("HOIKU_MAX_TIME_SECONDS", "10")


def _client(tmp_path, monkeypatch) -> TestClient:
    _base_env(tmp_path, monkeypatch)
    module = load_service_module("hoiku-app/app/main.py")
    return TestClient(module.app)


def _overlay_client(tmp_path, monkeypatch) -> TestClient:
    _base_env(tmp_path, monkeypatch)
    monkeypatch.setenv("HOIKU_OVERLAY_DIR", str(OVERLAY))
    monkeypatch.setenv("HOIKU_CUSTOMIZATION", "hoiku_overlay_example:ExampleCityCustomization")
    module = load_service_module("hoiku-app/app/main.py")
    return TestClient(module.app)


def test_sample_match_export_and_isolate_owners(tmp_path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    created = client.post("/cases", headers=HEADERS, json={"title": "令和8年度一次"})
    assert created.status_code == 200, created.text
    case_id = created.json()["id"]
    assert created.json()["title"] == "令和8年度一次"
    assert created.json()["matched"] is False

    sampled = client.post(f"/cases/{case_id}/sample", headers=HEADERS)
    assert sampled.status_code == 200, sampled.text
    assert sampled.json()["childrenName"] == "申込者データ_デモ.csv"
    assert sampled.json()["daycaresName"] == "保育所データ_デモ.csv"
    assert sampled.json()["combinationName"] == "組み合わせデータ_デモ.csv"

    children_file = client.get(f"/cases/{case_id}/files/children", headers=HEADERS)
    assert children_file.status_code == 200
    assert "申請者番号" in children_file.content.decode("utf-8")
    daycares_file = client.get(f"/cases/{case_id}/files/daycares", headers=HEADERS)
    assert daycares_file.status_code == 200
    assert "保育所ID" in daycares_file.content.decode("utf-8")
    combination_file = client.get(f"/cases/{case_id}/files/combination", headers=HEADERS)
    assert combination_file.status_code == 200
    assert "ファミリーコード" in combination_file.content.decode("utf-8")

    checked = client.post(f"/cases/{case_id}/validate", headers=HEADERS)
    assert checked.status_code == 200, checked.text
    assert checked.json()["validation"]["ok"] is True
    assert checked.json()["validation"]["summary"]["children_count"] == 45
    assert checked.json()["validation"]["summary"]["daycares_count"] == 8

    matched = client.post(f"/cases/{case_id}/match", headers=HEADERS)
    assert matched.status_code == 200, matched.text
    body = matched.json()
    assert body["matched"] is True
    assert body["applied"] == 45
    assert body["assigned"] + body["result"]["unassigned"] == 45
    assert body["result"]["unassigned"] >= 2
    assert body["result"]["transferBack"] >= 1
    rows = {row["childId"]: row for row in body["result"]["rows"]}
    assert rows["1024"]["daycareId"] == rows["1025"]["daycareId"]
    assert rows["1024"]["daycareId"]
    assert rows["1034"]["outcome"] == "待機"
    assert rows["1035"]["outcome"] == "待機"
    assert rows["1022"]["outcome"] == "在園継続"
    assert rows["1020"]["outcome"] == "転園"
    assert rows["1001"]["outcome"] == "第1希望"

    exported = client.get(f"/cases/{case_id}/files/result", headers=HEADERS)
    assert exported.status_code == 200
    assert exported.content[:2] == b"PK"

    listed = client.get("/cases", headers=HEADERS)
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == case_id
    other = dict(HEADERS)
    other["x-user-id"] = "user-b"
    hidden = client.get(f"/cases/{case_id}", headers=other)
    assert hidden.status_code == 404
    other_list = client.get("/cases", headers=other)
    assert other_list.json() == []


def test_validate_rejects_missing_files(tmp_path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    created = client.post("/cases", headers=HEADERS, json={"title": "空の案件"})
    case_id = created.json()["id"]
    checked = client.post(f"/cases/{case_id}/validate", headers=HEADERS)
    assert checked.status_code == 400
    match = client.post(f"/cases/{case_id}/match", headers=HEADERS)
    assert match.status_code == 400


def test_upload_csv_then_validate(tmp_path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    created = client.post("/cases", headers=HEADERS, json={"title": "手入力"})
    case_id = created.json()["id"]
    children = (SAMPLE / "申込者データ_デモ.csv").read_bytes()
    daycares = (SAMPLE / "保育所データ_デモ.csv").read_bytes()
    up_children = client.post(
        f"/cases/{case_id}/files",
        headers=HEADERS,
        data={"kind": "children"},
        files={"file": ("申込者データ_デモ.csv", children, "text/csv")},
    )
    assert up_children.status_code == 200, up_children.text
    up_daycares = client.post(
        f"/cases/{case_id}/files",
        headers=HEADERS,
        data={"kind": "daycares"},
        files={"file": ("保育所データ_デモ.csv", daycares, "text/csv")},
    )
    assert up_daycares.status_code == 200, up_daycares.text
    checked = client.post(f"/cases/{case_id}/validate", headers=HEADERS)
    assert checked.status_code == 200, checked.text
    assert checked.json()["valid"] is True


def test_overlay_config_surfaces_mapping_and_rules(tmp_path, monkeypatch) -> None:
    client = _overlay_client(tmp_path, monkeypatch)
    config = client.get("/config", headers=HEADERS)
    assert config.status_code == 200, config.text
    body = config.json()
    assert body["enabled"] is True
    # overlay の初期列名が /config に出る。
    assert body["mapping"]["output"]["result_daycare_name"] == "選考結果施設名"
    # overlay の説明文が /config に出る。
    assert body["dataRules"]["intro"].startswith("この棟では")
    assert body["dataRules"]["sections"][0]["heading"] == "点数"


def test_overlay_rebuilds_score_from_index(tmp_path, monkeypatch) -> None:
    client = _overlay_client(tmp_path, monkeypatch)
    created = client.post("/cases", headers=HEADERS, json={"title": "overlay"})
    case_id = created.json()["id"]
    children = (OVERLAY / "申込者データ_overlay.csv").read_bytes()
    daycares = (SAMPLE / "保育所データ_デモ.csv").read_bytes()
    up_children = client.post(
        f"/cases/{case_id}/files",
        headers=HEADERS,
        data={"kind": "children"},
        files={"file": ("申込者データ_overlay.csv", children, "text/csv")},
    )
    assert up_children.status_code == 200, up_children.text
    up_daycares = client.post(
        f"/cases/{case_id}/files",
        headers=HEADERS,
        data={"kind": "daycares"},
        files={"file": ("保育所データ_デモ.csv", daycares, "text/csv")},
    )
    assert up_daycares.status_code == 200, up_daycares.text

    checked = client.post(f"/cases/{case_id}/validate", headers=HEADERS)
    assert checked.status_code == 200, checked.text
    assert checked.json()["validation"]["ok"] is True

    matched = client.post(f"/cases/{case_id}/match", headers=HEADERS)
    assert matched.status_code == 200, matched.text
    body = matched.json()
    rows = {row["childId"]: row for row in body["result"]["rows"]}
    # 指数合計が最大の 1001 が、空きの少ない第1希望（10）を取る。
    assert rows["1001"]["daycareId"] == "10"
    assert rows["1001"]["outcome"] == "第1希望"
    # overlay が作り直した点数が表示に出る。
    assert str(rows["1001"]["score"]).strip() != ""
    # 指数合計が最小の 1004 は空きが尽きて待機になる。
    assert rows["1004"]["outcome"] == "待機"


def test_overlay_bad_spec_fails_at_startup(tmp_path, monkeypatch) -> None:
    _base_env(tmp_path, monkeypatch)
    monkeypatch.setenv("HOIKU_OVERLAY_DIR", str(OVERLAY))
    monkeypatch.setenv("HOIKU_CUSTOMIZATION", "hoiku_overlay_example:NotAClass")
    with pytest.raises(Exception):
        load_service_module("hoiku-app/app/main.py")
