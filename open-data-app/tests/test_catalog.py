import csv
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from app import catalog as catalog_module
from app.catalog import Catalog, CatalogError, import_snapshot
from app.import_snapshot import main


_SAMPLES = Path(__file__).resolve().parents[1] / "samples"
_POPULATION = "sample-population"
_RESOURCE = "sample-population-csv"


@pytest.fixture
def snapshot(tmp_path):
    root = tmp_path / "snapshot"
    shutil.copytree(_SAMPLES, root)
    return root / "manifest.json", tmp_path / "tenant-one.db"


def _edit(path, edit):
    manifest = json.loads(path.read_text(encoding="utf-8"))
    edit(manifest)
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return manifest


def _rewrite(manifest, key, data, encoding="utf-8"):
    spec = json.loads(manifest.read_text(encoding="utf-8"))[key]
    csv_path = manifest.parent / spec["path"]
    csv_path.write_bytes(data.encode(encoding))
    digest = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    _edit(manifest, lambda body: body[key].update(sha256=digest, encoding=encoding))


def test_catalog_contract_and_local_population_asset(snapshot):
    manifest, db = snapshot
    result = import_snapshot(db, manifest)
    assert (result["datasets"], result["resources"], result["assets"]) == (2, 3, 1)
    assert len(result["sha256"]) == 64
    catalog = Catalog(db)
    page = catalog.search(category="人口・世帯")
    assert page == {
        "items": [catalog.detail(_POPULATION)], "total": 1, "offset": 0, "limit": 30,
        "version": "sample-2025-04-04",
    }
    dataset = page["items"][0]
    assert set(dataset) == {
        "id", "title", "description", "category", "year", "version", "sourceUrl", "updatedAt",
        "acquiredAt", "license", "resources",
    }
    assert dataset["year"] == "2025"
    assert dataset["updatedAt"] == "2025-04-02"
    assert dataset["acquiredAt"] == "2025-04-04"
    assert dataset["license"] == "CC BY 4.0"
    assert dataset["resources"] == [
        {"id": _RESOURCE, "title": "地区別・月別の人口と世帯数", "format": "csv",
         "hasFile": True, "analysisEnabled": True, "sourceUrl": "https://example.jp/open-data/population.csv",
         "updatedAt": "2025-04-02T00:00:00Z", "acquiredAt": "2025-04-04", "license": "CC BY 4.0"},
        {"id": "sample-population-notes", "title": "人口集計の説明資料", "format": "pdf",
         "hasFile": False, "analysisEnabled": False, "sourceUrl": "https://example.jp/open-data/population-notes.pdf",
         "updatedAt": "2025-04-02", "acquiredAt": "2025-04-04", "license": "CC BY 4.0"},
    ]
    assert catalog.detail("absent") is None
    assert catalog.asset("sample-population-notes") is None
    assert catalog.asset("sample-facilities-csv") is None
    asset = catalog.asset(_RESOURCE)
    assert asset["updatedAt"] == "2025-04-02T00:00:00Z"
    assert asset["acquiredAt"] == dataset["acquiredAt"]
    assert asset["datasetId"] == _POPULATION
    assert asset["analysisEnabled"] is True
    assert asset["columns"][2] == {
        "name": "人口", "type": "integer", "label": "人口", "unit": "人", "aggregatable": True,
    }
    local = Path(asset.pop("path"))
    assert local.is_absolute() and local.parent == db.with_suffix(".db.assets")
    assert catalog.assets() == [asset]
    assert hashlib.sha256(local.read_bytes()).hexdigest() == asset["sha256"]
    with local.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 9
    assert sum(int(row["人口"]) for row in rows if row["集計日"] == "2025-03-01") == 2617


def test_search_normalization_and_paging(snapshot):
    manifest, db = snapshot
    import_snapshot(db, manifest)
    catalog = Catalog(db)
    filtered = catalog.search(q="ｻﾝﾌﾟﾙ　人口", format="Text/CSV", year="２０２５年度")
    assert [row["id"] for row in filtered["items"]] == [_POPULATION]
    assert catalog.search(q="さんぷる 人口")["total"] == 1
    assert catalog.search(q="ｻﾝﾌﾟﾙ", normalized=False)["total"] == 0
    assert catalog.search(q="サンプル", normalized=False)["total"] == 2
    assert catalog.search(category="人口･世帯")["total"] == 1
    assert catalog.search(format="PDF", year=2025)["total"] == 1
    assert catalog.search(year="未知")["total"] == 0
    assert catalog.search(q="' OR 1 = 1 --")["total"] == 0
    assert catalog.search(q="施設", year="2025")["total"] == 0
    first = catalog.search(limit=1)
    second = catalog.search(limit=1, offset=1)
    assert first["total"] == second["total"] == 2
    assert first["items"] + second["items"] == catalog.search()["items"]
    assert catalog.search(offset=2)["items"] == []


def test_natural_search_ranks_specific_matches_and_limits_candidates(snapshot):
    manifest, db = snapshot
    import_snapshot(db, manifest)
    catalog = Catalog(db)
    queries = [" ｻﾝﾌﾟﾙ　施設 ", "サンプル", "サンプル 施設"]
    all_matches = catalog.search_natural(queries)
    assert [row["id"] for row in all_matches["items"]] == ["sample-facilities", _POPULATION]
    assert all_matches["version"] == "sample-2025-04-04"
    assert all_matches["hasMore"] is False
    first = catalog.search_natural(queries, limit=1)
    assert first["items"] == all_matches["items"][:1] and first["hasMore"] is True
    assert catalog.search_natural(["施設 人口とは無関係"])["items"] == []
    assert catalog.search_natural(["' OR 1 = 1 --"])["items"] == []
    assert catalog.search_natural([])["items"] == []


def test_separate_scope_and_empty_database(snapshot):
    manifest, db = snapshot
    other = db.with_name("tenant-two.db")
    assert Catalog(other).search() == {"items": [], "total": 0, "offset": 0, "limit": 30, "version": ""}
    assert not other.exists()
    assert Catalog(other).assets() == []
    assert Catalog(other).asset(_RESOURCE) is None
    import_snapshot(db, manifest)
    _edit(manifest, lambda body: body.update(version="other-1", assets=[]))
    import_snapshot(other, manifest)
    assert Catalog(db).asset(_RESOURCE) is not None
    assert Catalog(other).asset(_RESOURCE) is None
    assert Catalog(db).search()["version"] != Catalog(other).search()["version"]


def test_retry_history_and_reactivation(snapshot):
    manifest, db = snapshot
    first_manifest = manifest.read_bytes()
    result = import_snapshot(db, manifest)
    _edit(manifest, lambda body: None)  # Equivalent JSON formatting is a no-op.
    assert import_snapshot(db, manifest) == result
    _edit(manifest, lambda body: body.update(license="changed without a new version"))
    with pytest.raises(CatalogError, match="different fingerprint"):
        import_snapshot(db, manifest)
    assert Catalog(db).search()["version"] == result["version"]
    _edit(manifest, lambda body: body.update(version="v2", assets=[]))
    import_snapshot(db, manifest)
    assert Catalog(db).search()["version"] == "v2"
    assert not Catalog(db).detail(_POPULATION)["resources"][0]["hasFile"]
    assert Catalog(db).asset(_RESOURCE) is None
    with sqlite3.connect(db) as conn:
        history = set(conn.execute("SELECT version FROM versions"))
    assert history == {(result["version"],), ("v2",)}
    manifest.write_bytes(first_manifest)
    assert import_snapshot(db, manifest) == result
    assert Catalog(db).asset(_RESOURCE) is not None


def test_invalid_replacement_rolls_back_even_after_writes(snapshot, monkeypatch):
    manifest, db = snapshot
    old_meta = import_snapshot(db, manifest)
    catalog = Catalog(db)
    before = catalog.search()
    approved_before = catalog.asset(_RESOURCE)
    _edit(manifest, lambda body: body.update(version="v2"))

    def fail(_dataset):
        raise sqlite3.OperationalError("simulated failure while inserting catalog rows")

    monkeypatch.setattr(catalog_module, "_index_dataset", fail)
    with pytest.raises(CatalogError, match="simulated failure"):
        import_snapshot(db, manifest)
    assert catalog.search() == before
    assert catalog.asset(_RESOURCE) == approved_before
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT version FROM versions").fetchall() == [(old_meta["version"],)]


@pytest.mark.parametrize("section", ["datasetCsv", "resourceCsv", "asset"])
@pytest.mark.parametrize("flag", ["public", "nonPii"])
def test_each_raw_export_and_asset_requires_own_assertions(snapshot, section, flag):
    manifest, db = snapshot
    old_meta = import_snapshot(db, manifest)

    def remove_flag(body):
        body["version"] = "unapproved"
        spec = body["assets"][0] if section == "asset" else body[section]
        spec[flag] = "true"

    _edit(manifest, remove_flag)
    with pytest.raises(CatalogError, match="explicit public and nonPii"):
        import_snapshot(db, manifest)
    assert Catalog(db).search()["version"] == old_meta["version"]
    assert Catalog(db).asset(_RESOURCE) is not None


@pytest.mark.parametrize("bad_path", ["../outside.csv", "/absolute.csv", "https://example.jp/remote.csv", "C:\\outside.csv"])
def test_unsafe_local_paths_are_rejected(snapshot, bad_path):
    manifest, db = snapshot
    _edit(manifest, lambda body: body["assets"][0].update(path=bad_path))
    with pytest.raises(CatalogError, match="contained relative path"):
        import_snapshot(db, manifest)
    assert not db.exists()


@pytest.mark.parametrize("is_directory", [False, True])
def test_symlink_escape_is_rejected_before_hashing(snapshot, is_directory):
    manifest, db = snapshot
    outside = db.parent / "outside"
    outside.mkdir()
    shutil.copy(manifest.parent / "datasets.csv", outside / "datasets.csv")
    if is_directory:
        (manifest.parent / "link").symlink_to(outside, target_is_directory=True)
        path = "link/datasets.csv"
    else:
        (manifest.parent / "link.csv").symlink_to(outside / "datasets.csv")
        path = "link.csv"
    _edit(manifest, lambda body: body["datasetCsv"].update(path=path))
    with pytest.raises(CatalogError, match="cannot open local file"):
        import_snapshot(db, manifest)
    assert not db.exists()


def test_asset_copy_is_immutable_and_integrity_checked(snapshot):
    manifest, db = snapshot
    import_snapshot(db, manifest)
    catalog = Catalog(db)
    local = Path(catalog.asset(_RESOURCE)["path"])
    original = manifest.parent / "population.csv"
    original_bytes = original.read_bytes()
    original.write_bytes(b"edited outside the catalog")
    with pytest.raises(CatalogError, match="SHA-256 mismatch"):
        import_snapshot(db, manifest)
    assert local.read_bytes() == original_bytes
    assert catalog.asset(_RESOURCE) is not None
    local.chmod(0o644)
    local.write_bytes(b"edited in the catalog")
    assert catalog.asset(_RESOURCE) is None
    original.write_bytes(original_bytes)
    import_snapshot(db, manifest)
    assert catalog.asset(_RESOURCE) is not None


@pytest.mark.parametrize(
    ("source_edit", "error"),
    [
        (lambda data: data.replace("sample-facilities-csv,", "sample-population-csv,"), "duplicate resource id"),
        (lambda data: data.replace(",sample-facilities,", ",unknown,"), "unknown dataset"),
        (lambda data: data.replace("https://example.jp/open-data/population.csv", "file:///population.csv"),
         "invalid sourceUrl"),
    ],
)
def test_invalid_resource_data_does_not_replace_catalog(snapshot, source_edit, error):
    manifest, db = snapshot
    import_snapshot(db, manifest)
    original = Catalog(db).search()
    resources = (manifest.parent / "resources.csv").read_text(encoding="utf-8")
    _edit(manifest, lambda body: body.update(version="v2"))
    _rewrite(manifest, "resourceCsv", source_edit(resources))
    with pytest.raises(CatalogError, match=error):
        import_snapshot(db, manifest)
    assert Catalog(db).search() == original


def test_cp932_export_and_download_only_approval(snapshot):
    manifest, db = snapshot
    datasets = (manifest.parent / "datasets.csv").read_text(encoding="utf-8")
    _rewrite(manifest, "datasetCsv", datasets, encoding="cp932")
    _edit(manifest, lambda body: body["assets"][0].update(analysisEnabled=False, columns=[]))
    import_snapshot(db, manifest)
    dataset = Catalog(db).detail(_POPULATION)
    assert dataset["title"] == "サンプル市の人口統計"
    assert dataset["resources"][0]["hasFile"] is True
    assert dataset["resources"][0]["analysisEnabled"] is False
    assert Catalog(db).asset(_RESOURCE)["columns"] == []


def test_analysis_requires_matching_typed_csv_header(snapshot):
    manifest, db = snapshot
    _edit(manifest, lambda body: body["assets"][0]["columns"][0].update(name="存在しない列"))
    with pytest.raises(CatalogError, match="CSV headers do not match"):
        import_snapshot(db, manifest)
    assert not db.exists()


def test_cli_reports_snapshot_result(snapshot, capsys):
    manifest, db = snapshot
    assert main(["--db", str(db), "--manifest", str(manifest)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["version"] == Catalog(db).search()["version"]
    assert output["assets"] == 1


def test_portal_csv_without_urls_and_years_supports_join_links_and_keywords(snapshot):
    manifest, db = snapshot
    _rewrite(manifest, "datasetCsv", "公開番号,名称,分野,更新日,検索語\n42,統計一覧,統計,2026-01-02,ｼﾞﾝｺｳ\n")
    _rewrite(manifest, "resourceCsv", "連番,関連番号,名前,形式,更新日\n107,42,人口表,.CSV,2026-01-01\n")

    def setup(body):
        body["datasetCsv"].update(
            columns={"id": "公開番号", "title": "名称", "category": "分野", "keyword1": "検索語", "updatedAt": "更新日"},
            sourceUrlTemplate="https://example.jp/dataset/{id:0>5}/",
        )
        body["resourceCsv"].update(
            columns={"id": "連番", "datasetId": "関連番号", "title": "名前", "format": "形式", "updatedAt": "更新日"},
            sourceUrlTemplate="https://example.jp/resource/?id={id}",
        )
        body["assets"] = []

    _edit(manifest, setup)
    import_snapshot(db, manifest)
    row = Catalog(db).search(q="じんこう")["items"][0]
    assert row["id"] == "42" and row["year"] == ""
    assert row["sourceUrl"] == "https://example.jp/dataset/00042/"
    assert row["resources"][0]["sourceUrl"] == "https://example.jp/resource/?id=107"
    assert row["resources"][0]["format"] == "csv"
