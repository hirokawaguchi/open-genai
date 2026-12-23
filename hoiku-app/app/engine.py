"""ChilmAI の MatchingService を呼び、結果を画面向けに整える。"""

from __future__ import annotations

import io
from copy import deepcopy
from pathlib import Path
from typing import Any

from chilmai.generic.config import DEFAULT_CONFIG
from chilmai.generic.parser import InputParser
from chilmai.generic.service import MatchingService
from openpyxl import Workbook

from . import overlay
from .errors import HoikuError

# 指定が不正な overlay は、起動時にここで止める。黙って既定へ戻さない。
overlay.load()

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "sample"
CHILDREN_SAMPLE = SAMPLE_DIR / "申込者データ_デモ.csv"
DAYCARES_SAMPLE = SAMPLE_DIR / "保育所データ_デモ.csv"
COMBINATION_SAMPLE = SAMPLE_DIR / "組み合わせデータ_デモ.csv"

FILE_KINDS = ("children", "daycares", "combination")
FORMATS = {
    ".csv": "csv",
    ".xlsx": "xlsx",
    ".xlsm": "xlsx",
    ".xlsb": "xlsx",
    ".xls": "xlsx",
}


def default_mapping() -> dict[str, dict[str, str]]:
    base = deepcopy(DEFAULT_CONFIG)
    override = overlay.mapping_override()
    if override:
        for section, fields in override.items():
            if not isinstance(fields, dict):
                continue
            target = base.setdefault(section, {})
            for key, value in fields.items():
                if isinstance(value, str):
                    target[key] = value
    return base


def data_rules() -> dict[str, Any] | None:
    """データ画面に出す説明。overlay が無ければ None。"""
    return overlay.data_rules()


def detect_format(filename: str) -> str:
    suffix = Path(filename or "").suffix.lower()
    kind = FORMATS.get(suffix)
    if not kind:
        raise HoikuError("CSV または Excel のファイルを選んでください。")
    return kind


def sample_bytes(kind: str) -> tuple[str, bytes]:
    paths = {
        "children": CHILDREN_SAMPLE,
        "daycares": DAYCARES_SAMPLE,
        "combination": COMBINATION_SAMPLE,
    }
    path = paths.get(kind)
    if path is None:
        raise HoikuError("デモデータの種類が違います。")
    if not path.is_file():
        raise HoikuError("デモデータが見つかりません。", status=500)
    return path.name, path.read_bytes()


def _cell(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() == "nan":
        return ""
    if text.endswith(".0") and text[:-2].lstrip("-").isdigit():
        return text[:-2]
    return text


def _pref_rank(prefs: list[str], daycare_id: str) -> int | None:
    if not daycare_id:
        return None
    for index, pref in enumerate(prefs, start=1):
        if pref == daycare_id:
            return index
    return None


def _outcome(daycare_id: str, enrolled_id: str, rank: int | None) -> str:
    if not daycare_id:
        return "待機"
    if enrolled_id and daycare_id == enrolled_id:
        return "在園継続"
    if enrolled_id:
        return "転園"
    if rank == 1:
        return "第1希望"
    if rank:
        return f"第{rank}希望"
    return "割当"


def _service() -> MatchingService:
    kwargs: dict[str, Any] = {}
    pre = overlay.preprocessor()
    if pre is not None:
        kwargs["preprocessor"] = pre
    par = overlay.parser()
    if par is not None:
        kwargs["parser"] = par
    return MatchingService(**kwargs)


def _input_parser() -> Any:
    par = overlay.parser()
    return par if par is not None else InputParser()


def _call_kwargs(
    children: tuple[bytes, str] | None,
    daycares: tuple[bytes, str] | None,
    combination: tuple[bytes, str] | None,
    mapping: dict[str, dict[str, str]],
) -> dict[str, Any]:
    if children is None or daycares is None:
        raise HoikuError("申込者データと保育所データを入れてください。")
    kwargs: dict[str, Any] = {
        "children_file_bytes": children[0],
        "children_file_format": children[1],
        "daycares_file_bytes": daycares[0],
        "daycares_file_format": daycares[1],
        "mapping": mapping,
    }
    if combination is not None:
        kwargs["combination_file_bytes"] = combination[0]
        kwargs["combination_file_format"] = combination[1]
    return kwargs


def _error_message(exc: Exception) -> str:
    text = str(exc).strip()
    return text or "入力データを読めませんでした。"


def validate_files(
    children: tuple[bytes, str] | None,
    daycares: tuple[bytes, str] | None,
    combination: tuple[bytes, str] | None,
    mapping: dict[str, dict[str, str]],
) -> dict[str, Any]:
    try:
        result = _service().validate(**_call_kwargs(children, daycares, combination, mapping))
    except HoikuError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HoikuError(_error_message(exc)) from exc
    return {
        "ok": bool(result.get("is_valid")),
        "errors": result.get("errors") or [],
        "warnings": result.get("warnings") or [],
        "summary": result.get("summary") or {},
    }


def match_files(
    children: tuple[bytes, str] | None,
    daycares: tuple[bytes, str] | None,
    combination: tuple[bytes, str] | None,
    mapping: dict[str, dict[str, str]],
    max_time_seconds: float,
) -> dict[str, Any]:
    try:
        result = _service().match(
            **_call_kwargs(children, daycares, combination, mapping),
            solver_config={"max_time_seconds": max_time_seconds},
        )
    except HoikuError:
        raise
    except ValueError as exc:
        detail = exc.args[1] if len(exc.args) > 1 and isinstance(exc.args[1], dict) else None
        if detail:
            messages = [
                str(item.get("message") or "")
                for item in (detail.get("errors") or [])
                if isinstance(item, dict)
            ]
            joined = " ".join(m for m in messages if m)
            raise HoikuError(joined or "入力データに誤りがあります。") from exc
        raise HoikuError(_error_message(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HoikuError(_error_message(exc)) from exc

    matched = result.get("matched_children") or {}
    lookup = _child_lookup(children, mapping)
    rows = []
    for row in result.get("output_rows") or []:
        if not isinstance(row, dict):
            continue
        child_id = _cell(row.get(mapping["children"]["child_id"], ""))
        daycare_id = _cell(row.get(mapping["output"]["result_daycare_id"], ""))
        extra = lookup.get(child_id) or {}
        enrolled_id = extra.get("enrolledDaycareId") or _cell(
            row.get(mapping["children"]["enrolled_daycare_id"], "")
        )
        prefs = extra.get("preferences") or []
        rank = _pref_rank(prefs, daycare_id)
        rows.append(
            {
                "childId": child_id,
                "householdId": _cell(row.get(mapping["children"]["household_id"], "")),
                "age": row.get(mapping["children"]["age"], ""),
                "score": extra.get("score") or "",
                "siblingPattern": extra.get("siblingPattern") or "",
                "enrolledDaycareId": enrolled_id,
                "preferenceRank": rank or "",
                "outcome": _outcome(daycare_id, enrolled_id, rank),
                "daycareId": daycare_id,
                "daycareName": _cell(row.get(mapping["output"]["result_daycare_name"], "")),
            }
        )
    assigned = sum(1 for row in rows if row["daycareId"])
    applied = len(rows) or int(matched.get("applied_total") or 0)
    unassigned = sum(1 for row in rows if not row["daycareId"])
    transfer_back = sum(1 for row in rows if row["outcome"] == "在園継続")
    by_age: dict[str, dict[str, int]] = {}
    for row in rows:
        age_key = _cell(row.get("age"))
        bucket = by_age.setdefault(age_key, {"applied": 0, "matched": 0})
        bucket["applied"] += 1
        if row["daycareId"]:
            bucket["matched"] += 1
    return {
        "matched": matched,
        "assigned": assigned,
        "applied": applied,
        "unassigned": unassigned,
        "transferBack": transfer_back,
        "byAge": by_age or (matched.get("by_age") or {}),
        "rows": rows,
        "meta": result.get("meta") or {},
        "outputColumns": result.get("output_columns") or [],
        "outputRows": result.get("output_rows") or [],
    }


def _child_lookup(
    children: tuple[bytes, str] | None,
    mapping: dict[str, dict[str, str]],
) -> dict[str, dict[str, Any]]:
    if children is None:
        return {}
    try:
        frame = _input_parser().parse_children(
            file_bytes=children[0],
            file_format=children[1],
            mapping=mapping.get("children", {}),
        )
    except Exception:  # noqa: BLE001
        return {}
    # overlay が点数やきょうだいを計算する場合は、表示も同じ値に合わせる。
    pre = overlay.preprocessor()
    if pre is not None:
        try:
            frame = pre.transform_children(frame)
        except Exception:  # noqa: BLE001
            pass
    pref_cols = sorted(
        [col for col in frame.columns if isinstance(col, str) and col.startswith("pref_")],
        key=lambda col: int(col.split("_")[1]),
    )
    lookup: dict[str, dict[str, Any]] = {}
    for _, item in frame.iterrows():
        child_id = _cell(item.get("child_id"))
        if not child_id:
            continue
        prefs = [_cell(item.get(col)) for col in pref_cols]
        lookup[child_id] = {
            "score": _cell(item.get("score_1")),
            "siblingPattern": _cell(item.get("sibling_pattern")),
            "enrolledDaycareId": _cell(item.get("enrolled_daycare_id")),
            "preferences": [pref for pref in prefs if pref],
        }
    return lookup


def build_xlsx(columns: list[str], rows: list[dict[str, Any]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "入所選考結果"
    sheet.append(list(columns))
    for row in rows:
        sheet.append([row.get(column, "") if isinstance(row, dict) else "" for column in columns])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
