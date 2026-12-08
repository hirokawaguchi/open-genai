"""試用計測と整形出力の証跡。利用者 ID、質問、セル値は記録しない。"""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TrialEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature: Literal["catalog", "analysis", "cleaning"]
    variant: Literal["current", "pilot", "raw", "api", "natural"]
    taskCode: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,23}$")
    success: bool
    elapsedSeconds: float = Field(ge=0, le=14400, allow_inf_nan=False)
    reworkSeconds: float = Field(ge=0, le=14400, allow_inf_nan=False)

    @model_validator(mode="after")
    def valid_comparison(self) -> TrialEvent:
        if self.feature != "catalog" and self.variant not in {"current", "pilot"}:
            raise ValueError("選択した比較区分はカタログ専用です。")
        if self.reworkSeconds > self.elapsedSeconds:
            raise ValueError("手直し時間は合計所要時間を超えられません。")
        return self


@contextmanager
def _db(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "trial.db")
    try:
        with db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY,
                    feature TEXT NOT NULL, variant TEXT NOT NULL, task TEXT NOT NULL,
                    success INTEGER NOT NULL, elapsed REAL NOT NULL, rework REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cleaning_exports (
                    resource TEXT NOT NULL, version TEXT NOT NULL, input_sha TEXT NOT NULL,
                    output_sha TEXT NOT NULL, changes TEXT NOT NULL,
                    PRIMARY KEY (resource, version, input_sha, output_sha, changes)
                );
                """
            )
            yield db
    finally:
        db.close()


def record_event(directory: Path, event: TrialEvent) -> None:
    with _db(directory) as db:
        db.execute(
            "INSERT INTO events(feature, variant, task, success, elapsed, rework) VALUES (?, ?, ?, ?, ?, ?)",
            (event.feature, event.variant, event.taskCode, event.success, event.elapsedSeconds, event.reworkSeconds),
        )


def record_export(
    directory: Path, resource: str, version: str | None, input_sha: str, output_sha: str, changes: list[dict],
) -> None:
    # 変更内容の説明は、利用者の入力した列名・セル値を含み得る。
    counts = [
        {"code": change["code"], "count": change["count"]}
        for change in changes
        if isinstance(change.get("code"), str)
        and re.fullmatch(r"[a-zA-Z0-9_-]{1,60}", change["code"])
        and isinstance(change.get("count"), int)
    ]
    with _db(directory) as db:
        db.execute(
            "INSERT OR IGNORE INTO cleaning_exports VALUES (?, ?, ?, ?, ?)",
            (resource, version or "", input_sha, output_sha, json.dumps(counts)),
        )


def events_csv(directory: Path) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("feature", "variant", "taskCode", "success", "elapsedSeconds", "reworkSeconds"))
    with _db(directory) as db:
        writer.writerows(db.execute(
            "SELECT feature, variant, task, success, elapsed, rework FROM events ORDER BY 1, 2, 3, 4, 5, 6"
        ))
    return output.getvalue().encode("utf-8")


def exports_jsonl(directory: Path) -> bytes:
    output = io.StringIO()
    with _db(directory) as db:
        for resource, version, source, result, changes in db.execute(
            "SELECT resource, version, input_sha, output_sha, changes FROM cleaning_exports ORDER BY 1, 2, 3, 4, 5"
        ):
            output.write(json.dumps({
                "resourceId": resource, "version": version,
                "inputSha256": source, "outputSha256": result, "changes": json.loads(changes),
            }, ensure_ascii=False))
            output.write("\n")
    return output.getvalue().encode("utf-8")
