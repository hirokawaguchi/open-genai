"""SQLite catalog backed by explicitly approved, offline snapshots.

The UTF-8 JSON manifest has this interface (see samples/manifest.json):

* ``version`` and ``acquiredAt`` identify the snapshot and acquisition date.
  Optional ``sourceUrl``, ``updatedAt`` and ``license`` provide metadata defaults.
* ``datasetCsv`` and ``resourceCsv`` each specify a manifest-relative ``path``,
  ``sha256``, ``public: true`` and ``nonPii: true``. Optional ``encoding`` defaults
  to ``utf-8-sig``; ``columns`` maps a field to a header or an ordered alias list.
  Dataset fields: id, title, description, category, year, keyword1, keyword2,
  keyword3, sourceUrl, updatedAt, acquiredAt, license. Resource fields: id,
  datasetId, title, format, sourceUrl, updatedAt, acquiredAt, license.
  Add ``sourceUrlTemplate`` if the CSV omits per-row URLs (``{id}`` and
  ``{datasetId}``, optionally zero padded e.g. ``{id:0>5}``). id/title and resource datasetId/format are
  required. An explicit mapping must match a header; default optional aliases
  may be absent. Dates accept ISO dates/timestamps and YYYY/MM/DD or YYYY年M月D日.
* Each optional ``assets`` entry identifies a ``resourceId`` and specifies its
  own ``path``, ``sha256``, ``public: true``, ``nonPii: true``. CSV analysis is
  opt-in with ``analysisEnabled: true`` and a complete ordered ``columns``
  schema (name, type; optional label, unit, aggregatable). Analysis CSVs must
  be UTF-8 (a BOM is fine); the declared types guide consumers and do not
  replace cell-level analysis/cleansing. CSV and XLSX are approved file formats;
  other portal formats remain metadata-only and XLSX cannot enable analysis.
  An optional ``odsProfile`` declares standard field checks for cleaned output.

The operator supplies the trust assertions and expected checksums. Nothing is
fetched from a URL. An import atomically activates one snapshot, remembers
previous version fingerprints, and keeps approved binaries in the sibling
``<db filename>.assets`` directory; keep that directory with the DB. Reusing an
imported version with a different manifest fingerprint is an error.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import string
import tempfile
import unicodedata
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Iterator
from urllib.parse import urlsplit

from .ods import OdsProfile


class CatalogError(ValueError):
    """The snapshot or its backing catalog is invalid."""


_APP_ID = 0x4F444154  # ODAT
_SCHEMA_VERSION = 1
_SHA256 = re.compile(r"[0-9a-f]{64}")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}")
_TYPES = {"string", "integer", "number", "date"}
_ENCODINGS = {"utf-8", "utf-8-sig", "cp932", "shift_jis", "euc_jp"}
_LOCAL_FORMATS = {"csv", "xlsx"}
_MAX_ASSET_BYTES = 64 * 1024 * 1024
_METADATA_ALIASES = {
    "sourceUrl": ("sourceUrl", "source_url", "url"),
    "updatedAt": ("updatedAt", "updated_at", "modified", "last_modified"),
    "acquiredAt": ("acquiredAt", "acquired_at"),
    "license": ("license", "license_title", "license_id"),
}
_DATASET_ALIASES = {
    "id": ("id", "datasetId", "dataset_id", "package_id"),
    "title": ("title", "name"),
    "description": ("description", "notes"),
    "category": ("category", "group"),
    "year": ("year", "data_year", "fiscal_year"),
    "keyword1": ("keyword1", "keyword_1"),
    "keyword2": ("keyword2", "keyword_2"),
    "keyword3": ("keyword3", "keyword_3"),
    **_METADATA_ALIASES,
}
_RESOURCE_ALIASES = {
    "id": ("id", "resourceId", "resource_id"),
    "datasetId": ("datasetId", "dataset_id", "package_id"),
    "title": ("title", "name"),
    "format": ("format", "file_format", "mimetype"),
    **_METADATA_ALIASES,
}
_MEDIA_FORMATS = {
    "text/csv": "csv",
    "text/tab-separated-values": "tsv",
    "application/json": "json",
    "application/geo+json": "geojson",
    "application/pdf": "pdf",
    "application/zip": "zip",
    "application/vnd.ms-excel": "xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
}
_SCHEMA = (
    """CREATE TABLE versions (
        version TEXT PRIMARY KEY, sha256 TEXT NOT NULL, acquired_at TEXT NOT NULL
    )""",
    """CREATE TABLE active_snapshot (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1), version TEXT NOT NULL
    )""",
    """CREATE TABLE datasets (
        id TEXT PRIMARY KEY, document TEXT NOT NULL, title_sort TEXT NOT NULL,
        search_text TEXT NOT NULL, normalized_text TEXT NOT NULL,
        category TEXT NOT NULL, normalized_category TEXT NOT NULL, year TEXT NOT NULL
    )""",
    """CREATE TABLE formats (
        format TEXT NOT NULL, dataset_id TEXT NOT NULL,
        PRIMARY KEY (format, dataset_id)
    )""",
    "CREATE TABLE assets (id TEXT PRIMARY KEY, document TEXT NOT NULL)",
)


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _object(value: object, field: str) -> dict:
    if not isinstance(value, dict):
        raise CatalogError(f"{field} must be an object")
    return value


def _text(value: object, field: str, *, required: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value or (required and not value.strip()):
        raise CatalogError(f"invalid {field}")
    return value.strip()


def _normalize(value: str) -> str:
    # NFKC folds full/half width; katakana and hiragana are equivalent in search.
    folded = unicodedata.normalize("NFKC", value).casefold()
    kana = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in folded)
    return " ".join(kana.split())


def _format(value: str) -> str:
    value = _normalize(value).lstrip(".")
    return _MEDIA_FORMATS.get(value, value)


def _identifier(value: object, field: str) -> str:
    value = _text(value, field, required=True)
    if not _ID.fullmatch(value):
        raise CatalogError(f"invalid {field}: {value!r}")
    return value


def _url(value: str) -> str:
    if not value:
        return ""
    try:
        parts = urlsplit(value)
        if (
            parts.scheme in {"http", "https"} and parts.hostname and parts.username is None
            and "\\" not in value and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)
        ):
            _ = parts.port  # Also reject malformed/out-of-range explicit ports.
            return value
    except ValueError:
        pass
    raise CatalogError(f"invalid sourceUrl: {value!r}")


def _date(value: str, field: str) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKC", value)
    match = re.fullmatch(r"(\d{4})(?:-|/|年)(\d{1,2})(?:-|/|月)(\d{1,2})日?", value)
    try:
        if match:
            return date(*map(int, match.groups())).isoformat()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}.*", value):
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if stamp.tzinfo is not None:
                stamp = stamp.astimezone(timezone.utc)
                return stamp.isoformat().replace("+00:00", "Z")
            return stamp.isoformat()
    except (ValueError, OverflowError):
        pass
    raise CatalogError(f"invalid {field}: {value!r}")


def _year(value: str) -> str:
    if not value:
        return ""
    match = re.fullmatch(r"([0-9]{4})(?:年度?)?", _normalize(value))
    if not match or match[1] == "0000":
        raise CatalogError(f"invalid year: {value!r}")
    return match[1]


def _metadata(values: dict, defaults: dict) -> dict:
    return {
        "sourceUrl": _url(values.get("sourceUrl") or defaults.get("sourceUrl", "")),
        "updatedAt": _date(values.get("updatedAt") or defaults.get("updatedAt", ""), "updatedAt"),
        "acquiredAt": _date(values.get("acquiredAt") or defaults.get("acquiredAt", ""), "acquiredAt"),
        "license": values.get("license") or defaults.get("license", ""),
    }


def _row_url(spec: dict, values: dict, *, resource_id: str, dataset_id: str) -> dict:
    template = _text(spec.get("sourceUrlTemplate", ""), "sourceUrlTemplate")
    if not template or values.get("sourceUrl"):
        return values
    formatter = string.Formatter()
    tokens = list(formatter.parse(template))
    if not any(field is not None for _, field, _, _ in tokens) or any(
        field is not None and (
            field not in {"id", "datasetId"} or conversion
            or (style and not re.fullmatch(r"0>[1-9][0-9]?", style))
        )
        for _, field, style, conversion in tokens
    ):
        raise CatalogError("invalid sourceUrlTemplate (use {id}, {datasetId}, or a zero-padded variant)")
    return {**values, "sourceUrl": template.format(id=resource_id, datasetId=dataset_id)}


def _unique_pairs(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise CatalogError(f"duplicate manifest key: {key}")
        result[key] = value
    return result


def _relative(value: object, field: str) -> PurePosixPath:
    value = _text(value, field, required=True)
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ".." in path.parts or "\\" in value or ":" in value:
        raise CatalogError(f"{field} must be a contained relative path")
    return path


@contextmanager
def _local_file(root: Path, relative: PurePosixPath) -> Iterator[BinaryIO]:
    # Open components relative to their directory descriptors to reject symlinks
    # without a check-then-open race. A FIFO must not block an offline import.
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in relative.parts[:-1]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise CatalogError(f"{relative} must be a regular file")
            with os.fdopen(fd, "rb", closefd=False) as source:
                yield source
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def _copy_and_hash(source: BinaryIO, target: BinaryIO | None = None, *, max_bytes: int | None = None) -> str:
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(1024 * 1024):
        size += len(chunk)
        if max_bytes is not None and size > max_bytes:
            raise CatalogError("local asset exceeds the size limit")
        digest.update(chunk)
        if target is not None:
            target.write(chunk)
    return digest.hexdigest()


def _stage(raw: object, field: str, root: Path, target: Path, *, max_bytes: int | None = None) -> tuple[dict, str]:
    spec = _object(raw, field)
    if spec.get("public") is not True or spec.get("nonPii") is not True:
        raise CatalogError(f"{field} requires explicit public and nonPii assertions")
    relative = _relative(spec.get("path"), f"{field}.path")
    expected = _text(spec.get("sha256"), f"{field}.sha256", required=True).lower()
    if not _SHA256.fullmatch(expected):
        raise CatalogError(f"invalid {field}.sha256")
    try:
        with _local_file(root, relative) as source, target.open("wb") as staged:
            if max_bytes is not None and os.fstat(source.fileno()).st_size > max_bytes:
                raise CatalogError(f"{field} exceeds the local asset size limit")
            actual = _copy_and_hash(source, staged, max_bytes=max_bytes)
    except OSError as exc:
        raise CatalogError(f"cannot open local file for {field}: {relative}") from exc
    if actual != expected:
        raise CatalogError(f"SHA-256 mismatch for {field}")
    return spec, actual


def _csv_rows(path: Path, spec: dict, defaults: dict, required: set[str], field: str) -> Iterator[dict]:
    mapping = _object(spec.get("columns", {}), f"{field}.columns")
    if mapping.keys() - defaults.keys():
        raise CatalogError(f"unknown {field} column mapping")
    encoding = _text(spec.get("encoding", "utf-8-sig"), f"{field}.encoding").lower()
    if encoding not in _ENCODINGS:
        raise CatalogError(f"unsupported {field}.encoding: {encoding}")
    with path.open(encoding=encoding, newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = [_normalize(_text(name, f"{field} header", required=True)) for name in next(reader, [])]
        if not header or len(header) != len(set(header)):
            raise CatalogError(f"{field} has missing or duplicate headers")
        header_index = {name: index for index, name in enumerate(header)}
        indices = {}
        for key, default_aliases in defaults.items():
            if key in mapping:
                aliases = mapping[key]
                if isinstance(aliases, str):
                    aliases = [aliases]
                if not isinstance(aliases, list) or not aliases:
                    raise CatalogError(f"invalid {field} aliases for {key}")
                aliases = [_normalize(_text(alias, f"{field} alias for {key}", required=True)) for alias in aliases]
            else:
                aliases = default_aliases
            index = next((header_index[_normalize(alias)] for alias in aliases
                          if _normalize(alias) in header_index), None)
            if index is None and (key in required or key in mapping):
                raise CatalogError(f"{field} is missing the header for {key}")
            if index is not None:
                indices[key] = index
        if len(set(indices.values())) != len(indices):
            raise CatalogError(f"{field} maps one header to multiple fields")
        for row in reader:
            if not row:
                continue
            label = f"{field} at line {reader.line_num}"
            if len(row) != len(header):
                raise CatalogError(f"{label} has the wrong number of columns")
            yield {key: _text(row[index], label, required=key in required) for key, index in indices.items()}


def _columns(value: object, field: str) -> list[dict]:
    if not isinstance(value, list):
        raise CatalogError(f"{field}.columns must be a list")
    columns = []
    seen = set()
    for raw in value:
        column = _object(raw, f"{field} column")
        name = _text(column.get("name"), f"{field} column name", required=True)
        kind = _text(column.get("type"), f"{field} column type", required=True)
        if name in seen or kind not in _TYPES:
            raise CatalogError(f"{field} has a duplicate column name or unsupported column type")
        seen.add(name)
        public = {
            "name": name, "type": kind,
            "label": _text(column.get("label", name), f"{field} column label"),
            "unit": _text(column.get("unit", ""), f"{field} column unit"),
        }
        if "aggregatable" in column:
            aggregation = column["aggregatable"]
            if type(aggregation) is not bool or (aggregation and kind not in {"integer", "number"}):
                raise CatalogError(f"invalid aggregatable flag for {field} column {name!r}")
            public["aggregatable"] = aggregation
        columns.append(public)
    return columns


def _validate_asset_csv(path: Path, columns: list[dict], field: str) -> None:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        if header != [column["name"] for column in columns]:
            raise CatalogError(f"{field} CSV headers do not match its approved columns")
        for row in reader:
            if len(row) != len(header) or any("\x00" in cell for cell in row):
                raise CatalogError(f"{field} has an invalid CSV row at line {reader.line_num}")


def _prepare(manifest: dict, root: Path, temp: Path) -> tuple[dict, dict, dict, dict, dict]:
    version = _text(manifest.get("version"), "version", required=True)
    if len(version) > 128:
        raise CatalogError("version is too long")
    defaults = _metadata({
        key: _text(manifest.get(key, ""), key, required=key == "acquiredAt")
        for key in _METADATA_ALIASES
    }, {})
    dataset_spec, _ = _stage(manifest.get("datasetCsv"), "datasetCsv", root, temp / "datasets")
    resource_spec, _ = _stage(manifest.get("resourceCsv"), "resourceCsv", root, temp / "resources")
    datasets: dict[str, dict] = {}
    for row in _csv_rows(temp / "datasets", dataset_spec, _DATASET_ALIASES, {"id", "title"}, "datasetCsv"):
        dataset_id = _identifier(row["id"], "dataset id")
        if dataset_id in datasets:
            raise CatalogError(f"duplicate dataset id: {dataset_id}")
        row = _row_url(dataset_spec, row, resource_id=dataset_id, dataset_id=dataset_id)
        datasets[dataset_id] = {
            "id": dataset_id, "title": row["title"], "description": row.get("description", ""),
            "category": row.get("category", ""), "year": _year(row.get("year", "")),
            "version": version, **_metadata(row, defaults), "resources": [],
            "_keywords": [row.get(f"keyword{i}", "") for i in range(1, 4)],
        }
    if not datasets:
        raise CatalogError("datasetCsv must contain at least one dataset")
    resources = {}
    for row in _csv_rows(temp / "resources", resource_spec, _RESOURCE_ALIASES,
                         {"id", "datasetId", "title", "format"}, "resourceCsv"):
        resource_id = _identifier(row["id"], "resource id")
        dataset_id = _identifier(row["datasetId"], "resource datasetId")
        if resource_id in resources:
            raise CatalogError(f"duplicate resource id: {resource_id}")
        if dataset_id not in datasets:
            raise CatalogError(f"resource {resource_id} refers to an unknown dataset: {dataset_id}")
        kind = _format(row["format"])
        if not kind:
            raise CatalogError(f"invalid resource format: {resource_id}")
        row = _row_url(resource_spec, row, resource_id=resource_id, dataset_id=dataset_id)
        metadata = _metadata(row, datasets[dataset_id])
        resources[resource_id] = (dataset_id, metadata, {
            "id": resource_id, "title": row["title"], "format": kind,
            "hasFile": False, "analysisEnabled": False, **metadata,
        })
    for dataset_id, _, resource in sorted(resources.values(), key=lambda entry: entry[2]["id"]):
        datasets[dataset_id]["resources"].append(resource)

    assets = {}
    staged = {}
    specs = manifest.get("assets", [])
    if not isinstance(specs, list):
        raise CatalogError("assets must be a list")
    for index, raw in enumerate(specs):
        field = f"assets[{index}]"
        spec = _object(raw, field)
        resource_id = _identifier(spec.get("resourceId"), f"{field}.resourceId")
        if resource_id in assets or resource_id not in resources:
            raise CatalogError(f"{field} refers to an unknown or duplicate approved resource: {resource_id}")
        dataset_id, metadata, resource = resources[resource_id]
        file = temp / f"asset-{index}"
        if resource["format"] not in _LOCAL_FORMATS:
            raise CatalogError(f"{field} format cannot be served as a local asset")
        _, digest = _stage(spec, field, root, file, max_bytes=_MAX_ASSET_BYTES)
        analysis = spec.get("analysisEnabled", False)
        columns = _columns(spec.get("columns", []), field)
        if type(analysis) is not bool or (analysis and (resource["format"] != "csv" or not columns)):
            raise CatalogError(f"{field} requires CSV format and approved columns to enable analysis")
        if resource["format"] == "csv" and columns:
            _validate_asset_csv(file, columns, field)
        resource.update(hasFile=True, analysisEnabled=analysis)
        assets[resource_id] = {
            "id": resource_id, "datasetId": dataset_id, "title": resource["title"],
            "format": resource["format"], "version": version, **metadata, "sha256": digest,
            "analysisEnabled": analysis, "columns": columns,
        }
        if "odsProfile" in spec:
            assets[resource_id]["odsProfile"] = OdsProfile.model_validate(spec["odsProfile"]).model_dump()
        staged[digest] = file

    return {"version": version, "acquiredAt": defaults["acquiredAt"],
            "sha256": hashlib.sha256(_json(manifest).encode()).hexdigest()}, datasets, resources, assets, staged


def _schema(conn: sqlite3.Connection, *, create: bool = False) -> bool:
    app_id = conn.execute("PRAGMA application_id").fetchone()[0]
    revision = conn.execute("PRAGMA user_version").fetchone()[0]
    if app_id == _APP_ID and revision == _SCHEMA_VERSION:
        return True
    if app_id or revision or conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
        raise CatalogError("not a supported open-data catalog database")
    if not create:
        return False
    for statement in _SCHEMA:
        conn.execute(statement)
    conn.execute(f"PRAGMA application_id = {_APP_ID}")
    conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    return True


def _asset_dir(db_path: Path) -> Path:
    return db_path.with_name(f"{db_path.name}.assets")


def _asset_is_intact(directory: Path, digest: str) -> bool:
    if not _SHA256.fullmatch(digest):
        return False
    try:
        with _local_file(directory, PurePosixPath(digest)) as source:
            return _copy_and_hash(source, max_bytes=_MAX_ASSET_BYTES) == digest
    except (CatalogError, OSError):
        return False


def _publish(directory: Path, staged: dict[str, Path]) -> None:
    if not staged:
        return
    directory.mkdir(exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise CatalogError("catalog asset storage must be a local directory")
    for digest, path in staged.items():
        if _asset_is_intact(directory, digest):
            continue
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as target:
            tmp = Path(target.name)
            try:
                with path.open("rb") as source:
                    shutil.copyfileobj(source, target)
                target.flush()
                os.fchmod(target.fileno(), 0o444)
                os.fsync(target.fileno())
                target.close()
                tmp.replace(directory / digest)
            finally:
                tmp.unlink(missing_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _index_dataset(dataset: dict) -> tuple:
    strings = [dataset[key] for key in ("id", "title", "description", "category", "year", "license")]
    strings.extend(dataset["_keywords"])
    for resource in dataset["resources"]:
        strings.extend(resource[key] for key in ("id", "title", "format"))
    text = "\n".join(strings)
    category = dataset["category"]
    document = {key: value for key, value in dataset.items() if key != "_keywords"}
    return (dataset["id"], _json(document), _normalize(dataset["title"]), text,
            _normalize(text), category, _normalize(category), dataset["year"])


def import_snapshot(db_path: Path, manifest_path: Path) -> dict:
    """Validate local inputs and atomically replace the active catalog."""
    db_path = Path(db_path).expanduser().resolve()
    try:
        manifest_path = Path(manifest_path).expanduser().resolve(strict=True)
        with _local_file(manifest_path.parent, PurePosixPath(manifest_path.name)) as source:
            manifest = _object(json.loads(source.read().decode("utf-8-sig"), object_pairs_hook=_unique_pairs),
                               "manifest")
        with tempfile.TemporaryDirectory(prefix="open-data-import-") as directory:
            meta, datasets, resources, assets, staged = _prepare(manifest, manifest_path.parent, Path(directory))
            db_path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(db_path, timeout=30)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                _schema(conn, create=True)
                previous = conn.execute("SELECT sha256 FROM versions WHERE version = ?", (meta["version"],)).fetchone()
                if previous and previous[0] != meta["sha256"]:
                    raise CatalogError(f"version {meta['version']!r} already has a different fingerprint")
                active = conn.execute("SELECT version FROM active_snapshot WHERE singleton = 1").fetchone()
                _publish(_asset_dir(db_path), staged)
                if not active or active[0] != meta["version"]:
                    conn.execute("INSERT OR IGNORE INTO versions VALUES (?, ?, ?)",
                                 (meta["version"], meta["sha256"], meta["acquiredAt"]))
                    conn.execute("DELETE FROM formats")
                    conn.execute("DELETE FROM assets")
                    conn.execute("DELETE FROM datasets")
                    conn.executemany("INSERT INTO datasets VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                     map(_index_dataset, datasets.values()))
                    conn.executemany("INSERT INTO formats VALUES (?, ?)", sorted({
                        (resource["format"], dataset_id) for dataset_id, _, resource in resources.values()
                    }))
                    conn.executemany("INSERT INTO assets VALUES (?, ?)",
                                     ((resource_id, _json(asset)) for resource_id, asset in assets.items()))
                    conn.execute("INSERT OR REPLACE INTO active_snapshot VALUES (1, ?)", (meta["version"],))
    except CatalogError:
        raise
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        raise CatalogError(f"snapshot import failed: {exc}") from exc
    return {**meta, "datasets": len(datasets), "resources": len(resources), "assets": len(assets)}


class Catalog:
    """Read the active snapshot in the caller's explicitly selected database."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path).expanduser().resolve()

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection | None]:
        if not self.db_path.exists():
            yield None
            return
        with closing(sqlite3.connect(f"{self.db_path.as_uri()}?mode=ro", uri=True, timeout=30)) as conn:
            conn.execute("BEGIN")
            yield conn if _schema(conn) else None

    def search(self, q: str = "", category: str = "", format: str = "", year: str | int = "",
               offset: int = 0, limit: int = 30, normalized: bool = True) -> dict:
        """Page by normalized title then ID. Raw search is a case-sensitive substring."""
        offset = min(max(int(offset), 0), 2**63 - 1)
        limit = min(max(int(limit), 1), 100)
        result = {"items": [], "total": 0, "offset": offset, "limit": limit, "version": ""}
        clauses = []
        params = []
        terms = _normalize(q).split() if normalized else ([q.strip()] if q.strip() else [])
        for term in dict.fromkeys(terms):
            column = "normalized_text" if normalized else "search_text"
            clauses.append(f"instr({column}, ?) > 0")
            params.append(term)
        if category:
            clauses.append("normalized_category = ?" if normalized else "category = ?")
            params.append(_normalize(category) if normalized else category)
        if format:
            clauses.append("EXISTS (SELECT 1 FROM formats f WHERE f.format = ? AND f.dataset_id = d.id)")
            params.append(_format(format) if normalized else format)
        if year:
            if normalized:
                try:
                    year = _year(str(year))
                except CatalogError:
                    year = "!"  # A nonempty invalid year cannot select uncategorized rows.
            clauses.append("year = ?")
            params.append(str(year))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._read() as conn:
            if conn is not None:
                active = conn.execute("SELECT version FROM active_snapshot WHERE singleton = 1").fetchone()
                if active:
                    result["version"] = active[0]
                result["total"] = conn.execute(f"SELECT count(*) FROM datasets d{where}", params).fetchone()[0]
                rows = conn.execute(
                    f"SELECT document FROM datasets d{where} ORDER BY title_sort, id LIMIT ? OFFSET ?",
                    (*params, limit, offset),
                )
                result["items"] = [json.loads(row[0]) for row in rows]
        return result

    def search_natural(self, queries: list[str], limit: int = 10) -> dict:
        """Rank keyword variants against one consistent active snapshot."""
        limit = min(max(int(limit), 1), 100)
        variants = list(dict.fromkeys(
            tuple(dict.fromkeys(_normalize(query).split())) for query in queries
        ))
        variants = [terms for terms in variants if terms]
        result = {"items": [], "hasMore": False, "version": ""}
        with self._read() as conn:
            if conn is None:
                return result
            active = conn.execute("SELECT version FROM active_snapshot WHERE singleton = 1").fetchone()
            if active:
                result["version"] = active[0]
            if variants:
                # The earlier, more specific variants outrank the broad fallback variants.
                weights = []
                params = []
                for index, terms in enumerate(variants):
                    tests = " AND ".join("instr(normalized_text, ?) > 0" for _ in terms)
                    weights.append(f"(CASE WHEN {tests} THEN {1 << (len(variants) - index - 1)} ELSE 0 END)")
                    params.extend(terms)
                score = " + ".join(weights)
                rows = conn.execute(
                    f"SELECT document FROM (SELECT document, title_sort, id, {score} AS score FROM datasets)"
                    " WHERE score > 0 ORDER BY score DESC, title_sort, id LIMIT ?",
                    (*params, limit + 1),
                ).fetchall()
                result["hasMore"] = len(rows) > limit
                result["items"] = [json.loads(row[0]) for row in rows[:limit]]
        return result

    def detail(self, dataset_id: str) -> dict | None:
        with self._read() as conn:
            row = conn.execute("SELECT document FROM datasets WHERE id = ?", (dataset_id,)).fetchone() if conn else None
            return json.loads(row[0]) if row else None

    def assets(self) -> list[dict]:
        """List approved asset metadata without internal filesystem paths."""
        with self._read() as conn:
            return [json.loads(row[0]) for row in conn.execute("SELECT document FROM assets ORDER BY id")] if conn else []

    def asset(self, resource_id: str) -> dict | None:
        """Resolve an approved, intact local asset for an internal consumer."""
        with self._read() as conn:
            row = conn.execute("SELECT document FROM assets WHERE id = ?", (resource_id,)).fetchone() if conn else None
        if not row:
            return None
        asset = json.loads(row[0])
        directory = _asset_dir(self.db_path)
        if not _asset_is_intact(directory, asset["sha256"]):
            return None
        return {**asset, "path": str(directory / asset["sha256"])}
