"""自治体標準ODSから選んだ項目の, 試用対象に限った適合チェック。"""

from __future__ import annotations

import csv
import io
import re
from datetime import date
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class OdsColumn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = Field(min_length=1, max_length=128)
    type: Literal["string", "integer", "number", "date"] = "string"
    required: bool = False


class OdsProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=64)
    sourceUrl: str = Field(max_length=1024)
    columns: list[OdsColumn] = Field(min_length=1, max_length=256)

    @field_validator("sourceUrl")
    @classmethod
    def https_source(cls, url: str) -> str:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username is not None or any(c.isspace() for c in url):
            raise ValueError("the ODS source must be a public HTTPS URL")
        return url

    @model_validator(mode="after")
    def unique_columns(self) -> OdsProfile:
        names = [col.name for col in self.columns]
        if any(not name.strip() for name in names) or len(set(names)) != len(names):
            raise ValueError("ODS column names must be distinct and nonempty")
        return self


def _type_matches(value: str, kind: str) -> bool:
    if kind == "string":
        return True
    if kind == "integer":
        return bool(re.fullmatch(r"[+-]?[0-9]+", value))
    if kind == "number":
        return bool(re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", value)) and Decimal(value).is_finite()
    try:
        return bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value)) and date.fromisoformat(value) is not None
    except ValueError:
        return False


def inspect_csv(profile: OdsProfile, result: bytes | None) -> dict:
    details = {
        "name": profile.name,
        "version": profile.version,
        "sourceUrl": profile.sourceUrl,
        "status": "not-evaluated",
        "issues": [],
        "issueCount": 0,
    }
    if result is None:
        return details

    def issue(code: str, message: str, location: str) -> None:
        details["issueCount"] += 1
        if len(details["issues"]) < 30:
            details["issues"].append({"code": code, "message": message, "location": location})

    rows = csv.reader(io.StringIO(result.decode("utf-8"), newline=""))
    header = {name: index for index, name in enumerate(next(rows))}
    checks = []
    for column in profile.columns:
        if column.name in header:
            checks.append((header[column.name], column))
        elif column.required:
            issue("ods_missing_column", f"標準プロファイルの必須列「{column.name}」がありません。", "見出し")
    for row_number, row in enumerate(rows, start=2):
        for index, column in checks:
            value = row[index]
            where = f"出力 {row_number} 行・{index + 1} 列"
            if not value.strip():
                if column.required:
                    issue("ods_required_value", f"標準プロファイルの必須項目「{column.name}」が空欄です。", where)
            elif not _type_matches(value, column.type):
                issue("ods_value_type", f"標準プロファイルの項目「{column.name}」の型を確認してください。", where)
    details["status"] = "needs-review" if details["issueCount"] else "matches-configured-rules"
    return details
